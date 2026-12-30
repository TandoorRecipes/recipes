<template>

    <v-list-item
        :prepend-icon="props.tour.icon"
        :class="{'text-disabled': props.tour.isFinished()}"
        @click="props.tour.startTour()"
    >
        {{ props.tour.name }}
        <template v-if="props.tour.isFinished()" #append>
            <v-icon icon="fa-solid fa-check" color="success"></v-icon>
        </template>
    </v-list-item>

</template>

<script setup lang="ts">

import type {Tour} from "@/composables/tours/useTour"

const props = defineProps<{tour: Tour}>()

</script>

<style scoped>

</style>