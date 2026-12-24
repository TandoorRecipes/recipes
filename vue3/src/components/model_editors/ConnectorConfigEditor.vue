<template>
    <model-editor-base
        :loading="loading"
        :dialog="dialog"
        @save="saveObject"
        @delete="deleteObject"
        @close="emit('close'); editingObjChanged = false"
        :is-update="isUpdate()"
        :is-changed="editingObjChanged"
        :model-class="modelClass"
        :object-name="editingObjName()"
        :editing-object="editingObj">
        <v-card-text>
            <v-form :disabled="loading">

                <v-text-field :label="$t('Name')" v-model="editingObj.name"></v-text-field>
                <v-select :label="$t('Type')" :items="[ConnectorConfigTypeEnum.HomeAssistant, ConnectorConfigTypeEnum.Webhook]" v-model="editingObj.type"></v-select>

                <v-text-field :label="$t('Url')" v-model="editingObj.url"></v-text-field>

                <template v-if="editingObj.type == ConnectorConfigTypeEnum.Webhook">
                    <v-combobox :label="$t('Events')" v-model="editingObj.webhookEvents" :items="WEBHOOK_EVENTS" multiple chips closable-chips
                                :hint="$t('WebhookEventsHelp')" persistent-hint></v-combobox>
                    <v-select :label="$t('Payload')" :items="[{title: $t('Full'), value: WebhookPayloadEnum.Full}, {title: $t('Minimal'), value: WebhookPayloadEnum.Minimal}]"
                              v-model="editingObj.webhookPayload" class="mt-2"></v-select>
                    <v-text-field :label="$t('Secret')" v-model="editingObj.webhookSecret" type="password" autocomplete="new-password"
                                  :hint="$t('WebhookSecretHelp')" persistent-hint></v-text-field>
                    <v-textarea :label="$t('Headers')" v-model="headersText" rows="2" auto-grow class="mt-2"
                                :hint="$t('WebhookHeadersHelp')" persistent-hint :error-messages="headersError"></v-textarea>

                    <v-checkbox :label="$t('Enabled')" v-model="editingObj.enabled"></v-checkbox>

                    <v-btn v-if="isUpdate()" :loading="testLoading" :disabled="editingObjChanged" prepend-icon="fa-solid fa-paper-plane" @click="sendTestEvent()">
                        {{ $t('SendTestEvent') }}
                    </v-btn>
                    <v-alert v-if="testResult" class="mt-2" density="compact" :type="testResult.ok ? 'success' : 'error'">
                        {{ testResult.ok ? $t('TestEventSent') : $t('TestEventFailed') }}: {{ testResult.status ?? '' }} {{ testResult.error ?? '' }}
                    </v-alert>
                </template>

                <template v-else>
                    <v-text-field :label="$t('Access_Token')" v-model="editingObj.token"></v-text-field>

                    <v-text-field label="Todo entity" v-model="editingObj.todoEntity"></v-text-field>
                    <v-checkbox :label="$t('SupportsDescriptionField')" hide-details v-model="editingObj.supportsDescriptionField"></v-checkbox>

                    <v-checkbox :label="$t('Enabled')" v-model="editingObj.enabled"></v-checkbox>

                    <h3> {{ $t('Events') }}</h3>
                    <v-checkbox :label="$t('ShoppingListEntry') + ' - ' + $t('Created')" hide-details v-model="editingObj.onShoppingListEntryCreatedEnabled"></v-checkbox>
                    <v-checkbox :label="$t('ShoppingListEntry') + ' - ' + $t('Updated')" hide-details v-model="editingObj.onShoppingListEntryUpdatedEnabled"></v-checkbox>
                    <v-checkbox :label="$t('ShoppingListEntry') + ' - ' + $t('Deleted')" hide-details v-model="editingObj.onShoppingListEntryDeletedEnabled"></v-checkbox>
                </template>

            </v-form>
        </v-card-text>
    </model-editor-base>

</template>

<script setup lang="ts">

import {onMounted, PropType, ref, watch} from "vue";
import {ApiApi, ConnectorConfig, ConnectorConfigTypeEnum, WebhookPayloadEnum, WebhookTestResponse} from "@/openapi";
import {ErrorMessageType, useMessageStore} from "@/stores/MessageStore";
import ModelEditorBase from "@/components/model_editors/ModelEditorBase.vue";
import {useModelEditorFunctions} from "@/composables/useModelEditorFunctions";

const props = defineProps({
    item: {type: {} as PropType<ConnectorConfig>, required: false, default: null},
    itemId: {type: [Number, String], required: false, default: undefined},
    itemDefaults: {type: {} as PropType<ConnectorConfig>, required: false, default: {} as ConnectorConfig},
    dialog: {type: Boolean, default: false}
})

const emit = defineEmits(['create', 'save', 'delete', 'close', 'changedState'])
const {
    setupState,
    deleteObject,
    saveObject,
    isUpdate,
    editingObjName,
    loading,
    editingObj,
    editingObjChanged,
    modelClass
} = useModelEditorFunctions<ConnectorConfig>('ConnectorConfig', emit)

/**
 * watch prop changes and re-initialize editor
 * required to embed editor directly into pages and be able to change item from the outside
 */
watch([() => props.item, () => props.itemId], () => {
    initializeEditor()
})

// object specific data (for selects/display)
const WEBHOOK_EVENTS = ['timer.*', 'timer.started', 'timer.paused', 'timer.resumed', 'timer.adjusted', 'timer.stopped', 'timer.finished']

const headersText = ref('')
const headersError = ref('')
const testLoading = ref(false)
const testResult = ref<WebhookTestResponse | null>(null)

/**
 * extra headers are entered as one "Name: value" per line; they are write only, so the field starts empty and
 * headers are only sent (and replaced) when the field was changed
 */
watch(headersText, (text) => {
    const headers: { [key: string]: string } = {}
    headersError.value = ''
    for (const line of text.split('\n')) {
        if (line.trim() == '') {
            continue
        }
        const separator = line.indexOf(':')
        if (separator < 1) {
            headersError.value = line
            return
        }
        headers[line.substring(0, separator).trim()] = line.substring(separator + 1).trim()
    }
    editingObj.value.webhookHeaders = headers
})

/**
 * defaults for new webhooks
 */
watch(() => editingObj.value.type, (type) => {
    if (type == ConnectorConfigTypeEnum.Webhook) {
        if (!editingObj.value.webhookPayload) {
            editingObj.value.webhookPayload = WebhookPayloadEnum.Full
        }
        if (!editingObj.value.webhookEvents || editingObj.value.webhookEvents.length == 0) {
            editingObj.value.webhookEvents = ['timer.*']
        }
    }
})

/**
 * send a test event to the saved webhook and show the result
 */
function sendTestEvent() {
    testLoading.value = true
    testResult.value = null
    new ApiApi().apiConnectorConfigTestCreate({id: editingObj.value.id!}).then(r => {
        testResult.value = r
    }).catch(err => {
        useMessageStore().addError(ErrorMessageType.FETCH_ERROR, err)
    }).finally(() => {
        testLoading.value = false
    })
}

onMounted(() => {
    initializeEditor()
})

/**
 * component specific state setup logic
 */
function initializeEditor(){
    setupState(props.item, props.itemId, {itemDefaults: props.itemDefaults})
}

</script>

<style scoped>

</style>