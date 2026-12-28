<template>
    <v-expansion-panels v-model="expandedPanels">
        <v-expansion-panel value="productTour">
            <v-expansion-panel-title class="text-h6">
                Recommended next steps
            </v-expansion-panel-title>
            <v-expansion-panel-text>
                <v-row>
                    <v-col md="3" cols="12">
                        Basics
                        <v-list nav density="compact">
                            <v-list-item
                                prepend-icon="$recipes"
                                :disabled="userPreferenceStore.userSettings.tourCreateRecipe"
                                @click="recipeTour.startTour()"
                            >
                                Create Recipe
                                <template v-if="userPreferenceStore.userSettings.tourCreateRecipe" #append>
                                    <v-icon icon="fa-solid fa-check" color="success"></v-icon>
                                </template>
                            </v-list-item>
                            <v-list-item prepend-icon="$import" @click="">Import Recipe</v-list-item>
                            <v-list-item prepend-icon="$search" @click="">Search Recipes</v-list-item>
                            <v-list-item :prepend-icon="TInviteLink.icon" @click="">Invite a user</v-list-item>
                            <v-list-item :prepend-icon="TUserSpace.icon" @click="">Manage Members</v-list-item>
                        </v-list>
                    </v-col>

                    <v-col md="3" cols="12">
                        Planning & Shopping
                        <v-list nav density="compact">
                            <v-list-item disabled prepend-icon="$mealplan" @click="">
                                Plan a meal
                                <template #append>
                                    <v-icon icon="fa-solid fa-check" color="success"></v-icon>
                                </template>
                            </v-list-item>
                            <v-list-item :prepend-icon="TSupermarketCategory.icon" @click="">Add a supermarket</v-list-item>
                            <v-list-item prepend-icon="$shopping" @click="">Use the shoppinglist</v-list-item>
                            <v-list-item prepend-icon="$pantry" @click="">Manage your pantry</v-list-item>
                        </v-list>
                    </v-col>

                    <v-col md="3" cols="12">
                        Properties
                        <v-list nav density="compact">
                            <v-list-item :prepend-icon="TPropertyType.icon" @click="">Properties</v-list-item>
                            <v-list-item :prepend-icon="TUnitConversion.icon" @click="">Conversions</v-list-item>
                            <v-list-item prepend-icon="fa-solid fa-table" @click="">Property Editor</v-list-item>

                        </v-list>
                    </v-col>

                    <v-col md="3" cols="12">
                        Advanced Features
                        <v-list nav density="compact">
                            <v-list-item :prepend-icon="TAutomation.icon" @click="">Automations</v-list-item>
                            <v-list-item :prepend-icon="TCustomFilter.icon" @click="">Saved Search</v-list-item>
                            <v-list-item prepend-icon="fa-solid fa-cloud-arrow-down" @click="">Data Import</v-list-item>
                        </v-list>
                    </v-col>
                </v-row>

                <div class="d-flex">
                    <v-spacer></v-spacer>
                    <v-btn class="text-caption text-medium-emphasis" variant="text" size="small" @click="markAllAsDone">
                        Mark all as done
                    </v-btn>
                </div>
            </v-expansion-panel-text>
        </v-expansion-panel>
    </v-expansion-panels>


</template>

<script setup lang="ts">

import {TAutomation, TCustomFilter, TInviteLink, TPropertyType, TSupermarketCategory, TUnitConversion, TUserSpace} from "@/types/Models.ts";
import {useCreateRecipeTour} from "@/composables/tours/useCreateRecipeTour.ts";
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore";
import {computed} from "vue";

const recipeTour = useCreateRecipeTour()
const userPreferenceStore = useUserPreferenceStore()

/**
 * maps the open state of the expansion panel to the device setting so the last state is remembered
 */
const expandedPanels = computed({
    get: () => userPreferenceStore.deviceSettings.start_showProductTour ? ['productTour'] : [],
    set: (value: string[] | string | undefined) => {
        userPreferenceStore.deviceSettings.start_showProductTour = Array.isArray(value) ? value.includes('productTour') : value == 'productTour'
    }
})

function markAllAsDone() {
    userPreferenceStore.userSettings.tourCreateRecipe = true
    userPreferenceStore.updateUserSettings(true)
}

</script>

<style scoped>

</style>