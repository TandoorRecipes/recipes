import asyncio
import logging
import queue
import threading
from asyncio import Task
from dataclasses import dataclass
from enum import Enum
from logging import Logger
from types import UnionType
from typing import List, Any, Dict, Optional, Type

from django.conf import settings
from django_scopes import scope

from cookbook.connectors.connector import Connector, ShoppingListEntryDTO, EventDTO
from cookbook.connectors.homeassistant import HomeAssistant
from cookbook.connectors.webhook import Webhook
from cookbook.models import ShoppingListEntry, Space, ConnectorConfig

REGISTERED_CLASSES: UnionType | Type = ShoppingListEntry


class ActionType(Enum):
    CREATED = 1
    UPDATED = 2
    DELETED = 3
    EVENT = 4


@dataclass
class Work:
    instance: REGISTERED_CLASSES | ConnectorConfig | EventDTO
    actionType: ActionType


class Singleton(type):
    _instances = {}

    def __call__(cls, *args, **kwargs):
        if cls not in cls._instances:
            cls._instances[cls] = super(Singleton, cls).__call__(*args, **kwargs)
        return cls._instances[cls]


# The way ConnectionManager works is as follows:
# 1. On init, it starts a worker & creates a queue for 'Work'
# 2. Then any time its called, it verifies the type of action (create/update/delete) and if the item is of interest, pushes the Work (non-blocking) to the queue.
# 3. The worker consumes said work from the queue.
# 3.1 If the work is of type ConnectorConfig, it flushes its cache of known connectors (per space.id)
# 3.2 If work is of type REGISTERED_CLASSES, it asynchronously fires of all connectors and wait for them to finish (runtime should depend on the 'slowest' connector)
# 4. Work is marked as consumed, and next entry of the queue is consumed.
# Each 'Work' is processed in sequential by the worker, so the throughput is about [workers * the slowest connector]
# The Singleton class is used for ConnectorManager to have a self-reference and so Python does not garbage collect it
class ConnectorManager(metaclass=Singleton):
    _logger: Logger
    _queue: queue.Queue
    _listening_to_classes = REGISTERED_CLASSES | ConnectorConfig

    def __init__(self):
        self._logger = logging.getLogger("recipes.connector")
        self._logger.debug("ConnectorManager initializing")
        self._queue = queue.Queue(maxsize=settings.EXTERNAL_CONNECTORS_QUEUE_SIZE)
        self._worker = threading.Thread(target=self.worker, args=(0, self._queue,), daemon=True)
        self._worker.start()

    # Called by post save & post delete signals
    def __call__(self, instance: Any, **kwargs) -> None:
        action_type: ActionType
        if "created" in kwargs and kwargs["created"]:
            action_type = ActionType.CREATED
        elif "created" in kwargs and not kwargs["created"]:
            action_type = ActionType.UPDATED
        elif "origin" in kwargs:
            action_type = ActionType.DELETED
        else:
            return

        self._add_work(action_type, instance)

    def _add_work(self, action_type: ActionType, *instances: REGISTERED_CLASSES):
        for instance in instances:
            if not isinstance(instance, self._listening_to_classes) or not hasattr(instance, "space"):
                continue
            try:
                _force_load_instance(instance)
                self._queue.put_nowait(Work(instance, action_type))
            except queue.Full:
                self._logger.info(f"queue was full, so skipping {action_type} of type {type(instance)}")

    @staticmethod
    def add_event(event: EventDTO) -> bool:
        """
        Queue an event that is not a model change (e.g. a recipe step timer) for all connectors of the event's space.
        Does nothing if external connectors are disabled.
        :return: True if the event was queued
        """
        if not ConnectorManager.is_initialized():
            return False
        manager = ConnectorManager()
        try:
            manager._queue.put_nowait(Work(event, ActionType.EVENT))
            return True
        except queue.Full:
            manager._logger.info(f"queue was full, so skipping event {event.name}")
            return False

    def stop(self):
        self._queue.put(None)
        self._worker.join(timeout=5)

    @classmethod
    def is_initialized(cls):
        return cls in cls._instances

    @staticmethod
    def add_work(action_type: ActionType, *instances: REGISTERED_CLASSES):
        """
        Manually inject work that failed to come in through the __call__ (aka Django signal)
        Before the work is processed, we check if the connectionManager is initialized, because if it's not, we don't want to accidentally initialize it.
        Be careful calling it, because it might result in a instance being processed twice.
        """
        if not ConnectorManager.is_initialized():
            return
        ConnectorManager()._add_work(action_type, *instances)

    @staticmethod
    def worker(worker_id: int, worker_queue: queue.Queue):
        logger = logging.getLogger("recipes.connector.worker")

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        logger.info(f"started ConnectionManager worker {worker_id}")

        # When multiple workers are used, please make sure the cache is shared across all threads, otherwise it might lead to un-expected behavior.
        _connectors_cache: Dict[int, List[Connector]] = dict()

        while True:
            try:
                item: Optional[Work] = worker_queue.get()
            except KeyboardInterrupt:
                break

            if item is None:
                break

            logger.debug(f"received {item.instance=} with {item.actionType=}")

            # If a Connector was changed/updated, refresh connector from the database for said space
            refresh_connector_cache = isinstance(item.instance, ConnectorConfig)

            space: Space = item.instance.space
            connectors: Optional[List[Connector]] = _connectors_cache.get(space.id)

            if connectors is None or refresh_connector_cache:
                if connectors is not None:
                    loop.run_until_complete(_close_connectors(connectors))

                with scope(space=space):
                    connectors: List[Connector] = list()
                    for config in space.connectorconfig_set.all():
                        config: ConnectorConfig = config
                        if not config.enabled:
                            continue

                        try:
                            connector: Optional[Connector] = ConnectorManager.get_connected_for_config(config)
                        except BaseException:
                            logger.exception(f"failed to initialize {config.name}")
                            continue

                        if connector is not None:
                            connectors.append(connector)

                    _connectors_cache[space.id] = connectors

            if len(connectors) == 0 or refresh_connector_cache:
                worker_queue.task_done()
                continue

            logger.debug(f"running {len(connectors)} connectors for {item.instance=} with {item.actionType=}")

            loop.run_until_complete(run_connectors(connectors, item.instance, item.actionType))
            worker_queue.task_done()

        logger.info(f"terminating ConnectionManager worker {worker_id}")

        from django.db import connection
        connection.close()

        asyncio.set_event_loop(None)
        loop.close()

    @staticmethod
    def get_connected_for_config(config: ConnectorConfig) -> Optional[Connector]:
        match config.type:
            case ConnectorConfig.HOMEASSISTANT:
                return HomeAssistant(config)
            case ConnectorConfig.WEBHOOK:
                return Webhook(config)
            case _:
                return None


def _force_load_instance(instance: REGISTERED_CLASSES):
    if isinstance(instance, ShoppingListEntry):
        _ = instance.food  # Force load food
        _ = instance.unit  # Force load unit
        _ = instance.created_by  # Force load created_by


async def _close_connectors(connectors: List[Connector]):
    tasks: List[Task] = [asyncio.create_task(connector.close()) for connector in connectors]

    if len(tasks) == 0:
        return

    try:
        await asyncio.gather(*tasks, return_exceptions=False)
    except BaseException:
        logging.exception("received an exception while closing one of the connectors")


async def run_connectors(connectors: List[Connector], instance: REGISTERED_CLASSES | EventDTO, action_type: ActionType):
    tasks: List[Task] = list()

    if isinstance(instance, EventDTO):
        for connector in connectors:
            tasks.append(asyncio.create_task(connector.on_event(instance)))

    if isinstance(instance, ShoppingListEntry):
        shopping_list_entry = ShoppingListEntryDTO.try_create_from_entry(instance)
        if shopping_list_entry is None:
            return

        match action_type:
            case ActionType.CREATED:
                for connector in connectors:
                    tasks.append(asyncio.create_task(connector.on_shopping_list_entry_created(shopping_list_entry)))
            case ActionType.UPDATED:
                for connector in connectors:
                    tasks.append(asyncio.create_task(connector.on_shopping_list_entry_updated(shopping_list_entry)))
            case ActionType.DELETED:
                for connector in connectors:
                    tasks.append(asyncio.create_task(connector.on_shopping_list_entry_deleted(shopping_list_entry)))

    if len(tasks) == 0:
        return

    try:
        # Wait for all async tasks to finish, if one fails, the others still continue.
        await asyncio.gather(*tasks, return_exceptions=False)
    except BaseException:
        logging.exception("received an exception from one of the connectors")
