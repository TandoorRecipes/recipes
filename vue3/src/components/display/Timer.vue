<template>
    <v-progress-linear :model-value="timerProgress" color="primary" height="5"></v-progress-linear>
    <v-alert :color="timerColor" class="rounded-0" variant="tonal">
        <v-alert-title><i class="fas fa-stopwatch mr-1"></i> {{ Duration.fromMillis(durationSeconds * 1000).toFormat('hh:mm:ss') }}</v-alert-title>
        {{$t('FinishedAt')}} {{ formatFinishTime(durationSeconds) }}
        <template #close>
            <v-btn-group divided>
                <v-btn width="40" @click="changeTimer(-60)"><i class="fas fa-minus"></i>1</v-btn>
                <v-btn width="40" @click="changeTimer(+60)"><i class="fas fa-plus"></i>1</v-btn>
                <v-btn width="40" @click="toggleTimer()"><i class="fas fa-fw" :class="{'fa-pause': timerRunning, 'fa-play': !timerRunning}"></i></v-btn>
                <v-btn width="40" @click="stopTimer()"><i class="fas fa-stop"></i></v-btn>
            </v-btn-group>
        </template>
    </v-alert>
</template>

<script setup lang="ts">
import {useI18n} from "vue-i18n";

const emit = defineEmits(['stop'])

import {computed, onBeforeUnmount, onMounted, ref, watch} from "vue";
import {DateTime, Duration} from "luxon";
import {ApiApi, TimerEventTypeEnum, TimerStateEnum} from "@/openapi";

const props = defineProps({
    seconds: {type: Number, required: true},
    // the following props are only used to report timer actions to webhooks (see reportTimerEvent)
    stepId: {type: Number, required: false, default: undefined},
    recipeId: {type: Number, required: false, default: undefined},
    stepNumber: {type: Number, required: false, default: undefined},
    name: {type: String, required: false, default: ''},
})

const {t} = useI18n()

/**
 * The timer is based on the wall clock instead of counting interval ticks, because browsers throttle or suspend
 * intervals in background tabs and while the screen is off. While running, the absolute end time is stored;
 * while paused, the remaining milliseconds are stored.
 */
const initialDurationSeconds = ref(props.seconds)
const timerRunning = ref(true)
const endTime = ref(Date.now() + props.seconds * 1000)
const pausedRemainingMs = ref(props.seconds * 1000)
const now = ref(Date.now())
const timerId = generateTimerId()

const remainingMs = computed(() => {
    return timerRunning.value ? Math.max(0, endTime.value - now.value) : pausedRemainingMs.value
})
const durationSeconds = computed(() => Math.ceil(remainingMs.value / 1000))

/**
 * Change timer color based on if the timer has time left or if its finished
 */
let timerColor = computed(() => {
    return (durationSeconds.value > 0) ? 'primary' : 'warning'
})

/**
 * calculate timer progress based on initial time and remaining time
 */
const timerProgress = computed(() => {
    if (initialDurationSeconds.value == 0) {
        return 100
    }
    return (1 - (durationSeconds.value / initialDurationSeconds.value)) * 100
})

let intervalId: ReturnType<typeof setInterval> | undefined

function updateNow() {
    now.value = Date.now()
}

/**
 * update the display right away when the page becomes visible again (e.g. screen turned back on)
 */
function onVisibilityChange() {
    if (document.visibilityState === 'visible') {
        updateNow()
    }
}

/**
 * lifecycle hook onMounted
 * refresh the current time regularly so the displayed remaining time updates
 */
onMounted(() => {
    intervalId = setInterval(updateNow, 250)
    document.addEventListener('visibilitychange', onVisibilityChange)
    reportTimerEvent(TimerEventTypeEnum.TimerStarted)
})

/**
 * report when the timer runs out while the page is active (best effort, the page might be suspended at that time)
 */
watch(durationSeconds, (newValue, oldValue) => {
    if (timerRunning.value && newValue == 0 && oldValue > 0) {
        reportTimerEvent(TimerEventTypeEnum.TimerFinished)
    }
})

onBeforeUnmount(() => {
    clearInterval(intervalId)
    document.removeEventListener('visibilitychange', onVisibilityChange)
})

/**
 * pause a running timer or resume a paused one
 */
function toggleTimer() {
    updateNow()
    if (timerRunning.value) {
        pausedRemainingMs.value = Math.max(0, endTime.value - now.value)
    } else {
        endTime.value = now.value + pausedRemainingMs.value
    }
    timerRunning.value = !timerRunning.value
    reportTimerEvent(timerRunning.value ? TimerEventTypeEnum.TimerResumed : TimerEventTypeEnum.TimerPaused)
}

/**
 * utility function to change the timer duration
 * also changes initial duration to keep progress correct
 * @param seconds number of seconds to change (positive to add time, negative to remove time)
 */
function changeTimer(seconds: number) {
    updateNow()
    if (timerRunning.value) {
        endTime.value = Math.max(now.value, endTime.value + seconds * 1000)
    } else {
        pausedRemainingMs.value = Math.max(0, pausedRemainingMs.value + seconds * 1000)
    }
    initialDurationSeconds.value = Math.max(0, initialDurationSeconds.value + seconds)
    reportTimerEvent(TimerEventTypeEnum.TimerAdjusted)
}

/**
 * stops the timer emitting the stop event and resetting the time to time initially passed via prop so it can be started again
 */
function stopTimer() {
    updateNow()
    reportTimerEvent(TimerEventTypeEnum.TimerStopped)
    endTime.value = now.value + props.seconds * 1000
    pausedRemainingMs.value = props.seconds * 1000
    initialDurationSeconds.value = props.seconds
    emit('stop')
}

/**
 * id that identifies this timer in webhook events, so receivers can match pause/stop to the right timer
 * crypto.randomUUID is only available in secure contexts (https), so fall back to a random string
 */
function generateTimerId(): string {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID()
    }
    return `${Date.now().toString(36)}-${Math.random().toString(36).substring(2, 12)}`
}

/**
 * report a timer action to the server, which sends it to the webhooks of the space that are subscribed to it
 * errors are only logged because the timer has to work without webhooks
 */
function reportTimerEvent(event: TimerEventTypeEnum) {
    if (props.stepId == undefined) {
        return
    }
    let state: TimerStateEnum = timerRunning.value ? TimerStateEnum.Running : TimerStateEnum.Paused
    if (event == TimerEventTypeEnum.TimerStopped) {
        state = TimerStateEnum.Stopped
    } else if (event == TimerEventTypeEnum.TimerFinished) {
        state = TimerStateEnum.Finished
    }

    new ApiApi().apiTimerEventCreate({
        timerEvent: {
            event: event,
            timer: {
                id: timerId,
                name: props.name,
                state: state,
                remainingSeconds: durationSeconds.value,
                totalSeconds: initialDurationSeconds.value,
                stepSeconds: props.seconds,
            },
            stepId: props.stepId,
            recipeId: props.recipeId,
            stepNumber: props.stepNumber,
        }
    }).catch(err => {
        console.debug('could not report timer event', event, err)
    })
}

/**
* formats a future time based on a duration in seconds from now
* displays the time in "hh:mm" format and adds a "+Xd" suffix if the target day differs from today
*/
function formatFinishTime(durationSeconds: number): string {
    const now = DateTime.now()
    const target = now.plus({ seconds: durationSeconds })
    let timeString = target.toLocaleString(DateTime.TIME_SIMPLE)
    const daysDifference = Math.floor(
        target.startOf('day').diff(now.startOf('day'), 'days').days
    )
    if (daysDifference >= 1) {
        const label = daysDifference === 1 ? t('Day') : t('Days');
        timeString += ` +${daysDifference} ${label}`;
    }
    return timeString
}

</script>

<style scoped>

</style>
