<template>
    <v-expansion-panels v-model="expandedPanels">
        <v-expansion-panel value="productTour">
            <v-expansion-panel-title class="text-h6">
                {{$t('RecommendedNextSteps')}}
            </v-expansion-panel-title>
            <v-expansion-panel-text>
                <v-row>
                    <v-col md="3" cols="12">
                        {{$t('Basics')}}
                        <v-list nav density="compact">
                            <tour-list-item :tour="useCreateRecipeTour()"></tour-list-item>
                            <tour-list-item :tour="useImportRecipeTour()"></tour-list-item>
<!--                            <v-list-item disabled prepend-icon="$search" @click="">Search Recipes</v-list-item>-->
                            <tour-list-item :tour="useManageSpaceTour()"></tour-list-item>
                        </v-list>
                    </v-col>

<!--                    <v-col md="3" cols="12">-->
<!--                        Planning & Shopping-->
<!--                        <v-list nav density="compact">-->
<!--                            <v-list-item disabled prepend-icon="$mealplan" @click="">-->
<!--                                Plan a meal-->
<!--                                <template #append>-->
<!--                                    <v-icon icon="fa-solid fa-check" color="success"></v-icon>-->
<!--                                </template>-->
<!--                            </v-list-item>-->
<!--                            <v-list-item disabled :prepend-icon="TSupermarketCategory.icon" @click="">Add a supermarket</v-list-item>-->
<!--                            <v-list-item disabled prepend-icon="$shopping" @click="">Use the shoppinglist</v-list-item>-->
<!--                            <v-list-item disabled prepend-icon="$pantry" @click="">Manage your pantry</v-list-item>-->
<!--                        </v-list>-->
<!--                    </v-col>-->

<!--                    <v-col md="3" cols="12">-->
<!--                        Properties-->
<!--                        <v-list nav density="compact">-->
<!--                            <v-list-item disabled :prepend-icon="TPropertyType.icon" @click="">Properties</v-list-item>-->
<!--                            <v-list-item disabled :prepend-icon="TUnitConversion.icon" @click="">Conversions</v-list-item>-->
<!--                            <v-list-item disabled prepend-icon="fa-solid fa-table" @click="">Property Editor</v-list-item>-->

<!--                        </v-list>-->
<!--                    </v-col>-->

<!--                    <v-col md="3" cols="12">-->
<!--                        Advanced Features-->
<!--                        <v-list nav density="compact">-->
<!--                            <v-list-item disabled :prepend-icon="TAutomation.icon" @click="">Automations</v-list-item>-->
<!--                            <v-list-item disabled :prepend-icon="TCustomFilter.icon" @click="">Saved Search</v-list-item>-->
<!--                            <v-list-item disabled prepend-icon="fa-solid fa-cloud-arrow-down" @click="">Data Import</v-list-item>-->
<!--                        </v-list>-->
<!--                    </v-col>-->
                </v-row>

                <div class="d-flex">
                    <v-spacer></v-spacer>
                    <v-btn class="text-caption text-medium-emphasis" variant="text" size="small" @click="finishAllTours">
                        Mark all as done
                    </v-btn>
                    <v-btn v-if="userPreferenceStore.serverSettings.debug" class="text-caption text-medium-emphasis" variant="text" size="small" @click="resetAllTours">
                        Mark all as undone
                    </v-btn>
                </div>
            </v-expansion-panel-text>
        </v-expansion-panel>
    </v-expansion-panels>


</template>

<script setup lang="ts">

import {TAutomation, TCustomFilter, TPropertyType, TSupermarketCategory, TUnitConversion} from "@/types/Models.ts";
import {useCreateRecipeTour} from "@/composables/tours/useCreateRecipeTour.ts";
import {useImportRecipeTour} from "@/composables/tours/useImportRecipeTour.ts";
import {useManageSpaceTour} from "@/composables/tours/useManageSpaceTour.ts";
import {useAllTours} from "@/composables/tours/useTour";
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore";
import {computed} from "vue";
import TourListItem from "@/components/dialogs/TourListItem.vue";

const userPreferenceStore = useUserPreferenceStore()
const {finishAllTours, resetAllTours} = useAllTours()

/**
 * maps the open state of the expansion panel to the device setting so the last state is remembered
 */
const expandedPanels = computed({
    get: () => userPreferenceStore.deviceSettings.start_showProductTour ? ['productTour'] : [],
    set: (value: string[] | string | undefined) => {
        userPreferenceStore.deviceSettings.start_showProductTour = Array.isArray(value) ? value.includes('productTour') : value == 'productTour'
    }
})

</script>

<style scoped>

</style>