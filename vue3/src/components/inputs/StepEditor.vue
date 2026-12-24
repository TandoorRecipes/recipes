<template>

    <v-card class="border-sm" variant="flat">
        <template #title>
            <v-card-title>
                {{ $t('Step') }} {{ props.stepIndex + 1 }} {{ step.name }}
            </v-card-title>
        </template>
        <template v-slot:append>
            <v-btn variant="plain" density="compact" icon>
                <v-icon icon="$menu"></v-icon>
                <v-menu activator="parent">
                    <v-list>
                        <v-list-item prepend-icon="fas fa-plus-circle" @click="showName = true" v-if="!showName && (step.name == null || step.name == '')">{{
                                $t('Name')
                            }}
                        </v-list-item>
                        <v-list-item prepend-icon="fas fa-plus-circle" @click="showTime = true" v-if="!showTime && step.time == 0">{{ $t('Time') }}</v-list-item>
                        <v-list-item prepend-icon="fas fa-plus-circle" @click="showFile = true" v-if="!showFile &&  step.file == null">{{ $t('File') }}</v-list-item>
                        <v-list-item prepend-icon="fas fa-plus-circle" @click="showRecipe = true" v-if="!showRecipe && step.stepRecipe == null">{{ $t('Recipe') }}</v-list-item>

                        <v-list-item>
                            <v-switch v-model="step.showIngredientsTable" :label="$t('ShowIngredients')" hide-details></v-switch>
                        </v-list-item>
                        <v-list-item>
                            <v-switch v-model="step.showAsHeader" :label="$t('Show_as_header')" hide-details></v-switch>
                        </v-list-item>
                        <v-list-item @click="emit('move')" prepend-icon="fa-solid fa-sort">
                            {{ $t('Move') }}
                        </v-list-item>

                        <v-list-item prepend-icon="$delete" @click="emit('delete')">{{ $t('Delete') }}</v-list-item>
                    </v-list>
                </v-menu>
            </v-btn>
        </template>

        <v-card-text>
            <v-text-field
                v-model="step.name"
                :label="$t('Name')"
                v-if="showName || (step.name != null && step.name != '')"
            ></v-text-field>

            <v-row>
                <v-col cols="12" md="6" v-if="showTime || step.time != 0">
                    <v-number-input :label="$t('Time')" v-model="step.time" :min="0" :step="5" control-variant="split"></v-number-input>
                </v-col>
                <v-col cols="12" md="6" v-if="showRecipe || step.stepRecipe != null">
                    <v-model-select model="Recipe" v-model="step.stepRecipeData" :chips="false"
                                  @update:modelValue="step.stepRecipe = (step.stepRecipeData != null) ? step.stepRecipeData.id! : null"></v-model-select>
                </v-col>
                <v-col cols="12" md="6" v-if="showFile || step.file != null">
                    <v-model-select model="UserFile" v-model="step.file"></v-model-select>
                </v-col>
            </v-row>

            <v-row dense class="mt-2" >
                <v-col cols="12"  data-tour="recipe-ingredients">
                    <v-label>{{ $t('Ingredients') }}</v-label>
                    <div v-if="!mobile">
                        <vue-draggable v-model="step.ingredients" handle=".drag-handle" :on-sort="sortIngredients" :empty-insert-threshold="25" group="ingredients">
                            <div v-for="(ingredient, index) in step.ingredients" :key="ingredient.id" dense>
                                <div class="pa-0 ma-0 text-center text-disabled" v-if="ingredient.originalText">
                                    <v-icon icon="$import" size="x-small"></v-icon>
                                    {{ ingredient.originalText }}
                                </div>
                                <div class="d-flex flex-nowrap">
                                    <div class="flex-col flex-grow-0 ma-1" style="min-width: 15%" v-if="!ingredient.isHeader">
                                        <div class="d-flex align-center">
                                            <v-icon icon="$dragHandle" class="drag-handle cursor-grab me-4"></v-icon>
                                            <v-number-input :id="`id_input_amount_${props.stepIndex}_${index}`" :label="$t('Amount')" v-model="ingredient.amount" density="compact"
                                                            hide-details control-variant="hidden" :disabled="ingredient.noAmount"
                                                            :precision="useUserPreferenceStore().userSettings.ingredientDecimals">
                                            </v-number-input>
                                        </div>
                                    </div>
                                    <div class="flex-col flex-grow-0  ma-1" style="min-width: 15%" v-if="!ingredient.isHeader ">
                                        <v-model-select model="Unit" v-model="ingredient.unit" density="compact" create hide-details
                                                      :disabled="ingredient.noAmount"></v-model-select>
                                    </div>
                                    <div class="flex-col flex-grow-1  ma-1" style="min-width: 15%" v-if="!ingredient.isHeader">
                                        <v-model-select model="Food" v-model="ingredient.food" density="compact" create hide-details></v-model-select>
                                    </div>
                                    <div class="flex-col ma-1" style="min-width: 15%" :class="{'flex-grow-1': ingredient.isHeader, 'flex-grow-0': !ingredient.isHeader}"
                                         @keydown.tab="event => handleIngredientNoteTab(event, index)">
                                        <v-text-field :label="(ingredient.isHeader) ? $t('Headline') : $t('Note')" v-model="ingredient.note" density="compact" hide-details>
                                            <template #prepend v-if="ingredient.isHeader">
                                                <v-icon icon="$dragHandle" class="drag-handle cursor-grab"></v-icon>
                                            </template>
                                        </v-text-field>
                                    </div>
                                    <div class="flex-col flex-grow-0 d-flex ma-1">
                                        <div class="d-flex align-center justify-center">
                                            <v-btn variant="plain" class="" density="compact" tabindex="-1" icon>
                                                <v-icon icon="$menu"></v-icon>
                                                <v-menu activator="parent">
                                                    <v-list>
                                                        <v-list-item>
                                                            <v-switch v-model="step.ingredients[index].isHeader" :label="$t('Headline')" hide-details></v-switch>
                                                        </v-list-item>
                                                        <v-list-item>
                                                            <v-switch v-model="step.ingredients[index].noAmount" :label="$t('Disable_Amount')" hide-details></v-switch>
                                                        </v-list-item>
                                                        <v-list-item v-if="!ingredient.isHeader" @click.stop>
                                                            <v-number-input :label="$t('Consumed_Fraction')" density="compact" hide-details control-variant="hidden"
                                                                            :min="0" :max="100" :precision="2" suffix="%" style="min-width: 220px"
                                                                            :disabled="ingredient.noAmount"
                                                                            :model-value="consumedFractionPercent(ingredient)"
                                                                            @update:model-value="(v: number) => setConsumedFractionPercent(ingredient, v)"></v-number-input>
                                                        </v-list-item>
                                                        <v-list-item @click="editingIngredientIndex = index; dialogIngredientSorter = true" prepend-icon="fa-solid fa-sort">
                                                            {{ $t('Move') }}
                                                        </v-list-item>
                                                        <v-list-item @click="step.ingredients.splice(index, 1)" prepend-icon="$delete">{{ $t('Delete') }}</v-list-item>
                                                    </v-list>
                                                </v-menu>
                                            </v-btn>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        </vue-draggable>
                    </div>

                    <v-list v-if="mobile">
                        <vue-draggable v-model="step.ingredients" handle=".drag-handle" :on-sort="sortIngredients" group="ingredients" empty-insert-threshold="25">
                            <v-list-item v-for="(ingredient, index) in step.ingredients" :key="ingredient.id" border
                                         @click="editingIngredientIndex = index; dialogIngredientEditor = true">
                                <ingredient-string :ingredient="ingredient"></ingredient-string>
                                <template #append>
                                    <v-icon icon="$dragHandle" class="drag-handle"></v-icon>
                                </template>
                            </v-list-item>

                        </vue-draggable>
                    </v-list>

                    <div class="text-center mt-2">
                        <v-btn icon="$create" variant="outlined" size="x-small" @click="insertAndFocusIngredient()"></v-btn>
                        <v-btn icon="fa-solid fa-clipboard-list" variant="outlined" size="x-small" class="ms-2" @click="dialogIngredientParser = true"></v-btn>
                    </div>

                </v-col>
                <v-col cols="12" data-tour="recipe-instructions">
                    <v-label>{{ $t('Instructions') }}</v-label>
                    <v-alert @click="dialogMarkdownEditor = true" class="mt-2 cursor-pointer" min-height="52px" v-if="mobile">
                        <template v-if="step.instruction != '' && step.instruction != null">
                            {{ step.instruction }}
                        </template>
                        <template v-else>
                            <i> {{ $t('InstructionsEditHelp') }} </i>
                        </template>
                    </v-alert>
                    <template v-else>
                        <p>
                            <step-markdown-editor v-model="step"></step-markdown-editor>
                        </p>
                    </template>
                </v-col>
            </v-row>


        </v-card-text>
    </v-card>

    <v-dialog
        v-model="dialogMarkdownEditor"
        :max-width="(mobile) ? '100vw': '75vw'"
        :fullscreen="mobile">
        <v-card>
            <v-closable-card-title :title="$t('Instructions')" v-model="dialogMarkdownEditor"></v-closable-card-title>
            <step-markdown-editor class="h-100" v-model="step"></step-markdown-editor>
            <v-card-actions v-if="!mobile">
                <v-btn @click="dialogMarkdownEditor = false">{{ $t('Close') }}</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>

    <v-dialog
        v-model="dialogIngredientParser"
        :max-width="(mobile) ? '100vw': '75vw'"
        :fullscreen="mobile">
        <v-card :loading="ingredientParserLoading">
            <v-closable-card-title :title="$t('Ingredients')" v-model="dialogIngredientParser"></v-closable-card-title>
            <v-card-text>
                <v-textarea v-model="ingredientTextInput" :placeholder="$t('paste_ingredients_placeholder')"></v-textarea>
            </v-card-text>
            <v-card-actions>
                <v-btn @click="parseAndInsertIngredients()" color="save" :loading="ingredientParserLoading">{{ $t('Add') }}</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>

    <step-ingredient-sorter-dialog :step-index="props.stepIndex" v-model:step="step" v-model:recipe="recipe" v-model="dialogIngredientSorter"
                                   :ingredient-index="editingIngredientIndex"></step-ingredient-sorter-dialog>

    <v-bottom-sheet v-model="dialogIngredientEditor">
        <v-card v-if="editingIngredientIndex >= 0">
            <v-closable-card-title :title="$t('Ingredient Editor')" v-model="dialogIngredientEditor"></v-closable-card-title>
            <v-card-text>
                <v-form>
                    <v-text-field :label="$t('Original_Text')" readonly v-model="step.ingredients[editingIngredientIndex].originalText"
                                  v-if="step.ingredients[editingIngredientIndex].originalText"></v-text-field>
                    <v-number-input v-model="step.ingredients[editingIngredientIndex].amount" inset control-variant="stacked" autofocus :label="$t('Amount')"
                                    :min="0" :precision="useUserPreferenceStore().userSettings.ingredientDecimals"
                                    :disabled="step.ingredients[editingIngredientIndex].noAmount"
                                    v-if="!step.ingredients[editingIngredientIndex].isHeader"></v-number-input>
                    <v-model-select model="Unit" v-model="step.ingredients[editingIngredientIndex].unit"  v-if="!step.ingredients[editingIngredientIndex].isHeader"
                                  :disabled="step.ingredients[editingIngredientIndex].noAmount"
                                  create></v-model-select>
                    <v-model-select model="Food" v-model="step.ingredients[editingIngredientIndex].food" v-if="!step.ingredients[editingIngredientIndex].isHeader"
                                  create></v-model-select>
                    <v-text-field :label="(step.ingredients[editingIngredientIndex].isHeader) ?$t('Headline')  : $t('Note')"
                                  v-model="step.ingredients[editingIngredientIndex].note"></v-text-field>

                    <v-checkbox
                        v-model="step.ingredients[editingIngredientIndex].isHeader"
                        :label="$t('Headline')"
                        :hint="$t('HeaderWarning')"
                        persistent-hint
                        @update:modelValue="step.ingredients[editingIngredientIndex].unit = null; step.ingredients[editingIngredientIndex].food = null; step.ingredients[editingIngredientIndex].amount = 0"
                    ></v-checkbox>
                    <v-checkbox
                        v-model="step.ingredients[editingIngredientIndex].noAmount"
                        :label="$t('Disable_Amount')"
                        v-if="!step.ingredients[editingIngredientIndex].isHeader"
                    ></v-checkbox>
                    <v-number-input :label="$t('Consumed_Fraction')" :hint="$t('ConsumedFractionHelp')" persistent-hint
                                    :min="0" :max="100" :precision="2" suffix="%" inset control-variant="stacked"
                                    :disabled="step.ingredients[editingIngredientIndex].noAmount"
                                    v-if="!step.ingredients[editingIngredientIndex].isHeader"
                                    :model-value="consumedFractionPercent(step.ingredients[editingIngredientIndex])"
                                    @update:model-value="(v: number) => setConsumedFractionPercent(step.ingredients[editingIngredientIndex], v)"></v-number-input>
                </v-form>
                <v-btn color="info" class="mt-2" @click="dialogIngredientEditor = false; dialogIngredientSorter = true" prepend-icon="fa-solid fa-sort">{{ $t('Move') }}</v-btn>
            </v-card-text>
            <v-card-actions>
                <v-btn @click="dialogIngredientEditor = false; deleteIngredientAtIndex(editingIngredientIndex); editingIngredientIndex = -1" color="delete" prepend-icon="$delete">
                    {{ $t('Delete') }}
                </v-btn>
                <v-btn @click="dialogIngredientEditor = false" color="save" prepend-icon="$save">{{ $t('Save') }}</v-btn>
            </v-card-actions>
        </v-card>
    </v-bottom-sheet>
</template>

<script setup lang="ts">
import {nextTick, ref} from 'vue'
import {ApiApi, Ingredient, ParsedIngredient, Recipe, Step} from "@/openapi";
import StepMarkdownEditor from "@/components/inputs/StepMarkdownEditor.vue";
import ModelSelect from "@/components/inputs/ModelSelect.vue";
import {useDisplay} from "vuetify";
import {VueDraggable} from "vue-draggable-plus";
import VClosableCardTitle from "@/components/dialogs/VClosableCardTitle.vue";
import IngredientString from "@/components/display/IngredientString.vue";
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore";
import {ErrorMessageType, useMessageStore} from "@/stores/MessageStore";
import StepIngredientSorterDialog from "@/components/dialogs/StepIngredientSorterDialog.vue";
import VModelSelect from "@/components/inputs/VModelSelect.vue";

const emit = defineEmits(['delete', 'move'])

/**
 * expose the ingredients properties consumed fraction (0-1, e.g. share of frying oil absorbed
 * into the served dish) as a percentage for editing
 * @param ingredient ingredient to read the fraction from
 */
function consumedFractionPercent(ingredient: Ingredient) {
    return Math.round((ingredient.propertiesConsumedFraction ?? 1) * 10000) / 100
}

/**
 * update the ingredients properties consumed fraction from a percentage input
 * @param ingredient ingredient to update
 * @param percent new value in percent, cleared inputs reset to 100%
 */
function setConsumedFractionPercent(ingredient: Ingredient, percent: number | null) {
    ingredient.propertiesConsumedFraction = (percent == null) ? 1 : Math.min(Math.max(percent, 0), 100) / 100
}

const step = defineModel<Step>({required: true})
const recipe = defineModel<Recipe>('recipe', {required: true})
const props = defineProps({
    stepIndex: {type: Number, required: true},
})

const {mobile} = useDisplay()

const showName = ref(false)
const showTime = ref(false)
const showRecipe = ref(false)
const showFile = ref(false)
const ingredientParserLoading = ref(false)

const dialogMarkdownEditor = ref(false)
const dialogIngredientEditor = ref(false)
const dialogIngredientParser = ref(false)
const dialogIngredientSorter = ref(false)

const editingIngredientIndex = ref(0)
const ingredientTextInput = ref("")

/**
 * sort function called by draggable when ingredient table is sorted
 */
function sortIngredients() {
    step.value.ingredients.forEach((value, index) => {
        value.order = index
    })
}

/**
 * parse ingredients from text input and add them as ingredients
 */
function parseAndInsertIngredients() {
    let api = new ApiApi()
    let ingredientList = ingredientTextInput.value.split(/\r?\n/)
    ingredientParserLoading.value = true

    api.apiIngredientParserPostCreate({ingredientParserRequest: {ingredients: ingredientList}}).then(r => {
        // clear out empty ingredients when pasting stuff (in part to remove initial ingredient)
        step.value.ingredients = step.value.ingredients.filter(i => i.food != null || i.note != null || i.amount != 0)

        step.value.ingredients = step.value.ingredients.concat(r.ingredients)

        ingredientTextInput.value = ""
        dialogIngredientParser.value = false

    }).catch(err => {
        useMessageStore().addError(ErrorMessageType.FETCH_ERROR, err)
    }).finally(() => {
        ingredientParserLoading.value = false
    })
}

/**
 * handle tab presses on the note field of the last ingredient to insert a new ingredient
 * @param event key event
 * @param index index tab was pressed at
 */
function handleIngredientNoteTab(event: KeyboardEvent, index: number) {
    if (step.value.ingredients.length == (index + 1) && !event.shiftKey && !event.altKey && !event.ctrlKey) {
        event.preventDefault()
        insertAndFocusIngredient()
    }
}

/**
 * insert a new ingredient and focus its first input
 */
function insertAndFocusIngredient() {
    let ingredient = {
        amount: 0,
        unit: useUserPreferenceStore().defaultUnitObj,
        food: null,
    } as Ingredient

    step.value.ingredients.push(ingredient)
    nextTick(() => {
        sortIngredients()
        if (mobile.value) {
            editingIngredientIndex.value = step.value.ingredients.length - 1
            dialogIngredientEditor.value = true
        } else {
            document.getElementById(`id_input_amount_${props.stepIndex}_${step.value.ingredients.length - 1}`).select()
        }
    })
}

/**
 * delete ingredient from step at given index
 * @param index
 */
function deleteIngredientAtIndex(index: number) {
    step.value.ingredients.splice(index, 1)
}

</script>


<style scoped>

</style>
