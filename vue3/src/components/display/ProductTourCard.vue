<template>
    <v-card>
        <v-card-title class="headline">Recommended next steps</v-card-title>
        <v-card-text>
            <v-row>
                <v-col md="3" cols="12">
                    Basics
                    <v-list nav density="compact">
                        <v-list-item prepend-icon="$recipes" @click="recipeTour.startTour()">
                            Create Recipe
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

        </v-card-text>
    </v-card>


</template>

<script setup lang="ts">

import {TAutomation, TCustomFilter, TInviteLink, TPropertyType, TSupermarketCategory, TUnitConversion, TUserSpace} from "@/types/Models.ts";
import {useCreateRecipeTour} from "@/composables/tours/useCreateRecipeTour.ts";

const recipeTour = useCreateRecipeTour()

</script>

<style scoped>

</style>