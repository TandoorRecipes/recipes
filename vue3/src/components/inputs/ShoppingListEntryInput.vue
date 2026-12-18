<template>
    <v-text-field ref="textInput" :label="$t('Shopping_input_placeholder')" density="compact" @keyup.enter="addIngredient()" v-model="ingredientInput" :loading="props.loading" hide-detail
                  v-if="!useUserPreferenceStore().deviceSettings.shopping_input_autocomplete">
        <template #append>
            <v-btn
                density="comfortable"
                @click="addIngredient()"
                :icon="ingredientInputIcon"
                color="create"
            ></v-btn>
        </template>
    </v-text-field>

    <Multiselect
        v-if="useUserPreferenceStore().deviceSettings.shopping_input_autocomplete"
        :placeholder="$t('Shopping_input_placeholder')"
        class="material-multiselect "
        v-model="ingredientModelInput"
        :options="search"
        :on-create="createObject"
        create-option
        @select="selectObject"
        @search-change="(query: string | null) => searchText = query ?? ''"
        :search-filter="filterOption"
        valueProp="id"
        label="name"
        :delay="300"
        :searchable="true"
        :strict="false"
        :classes="{
                dropdown: 'multiselect-dropdown z-3000',
                containerActive: '',
            }"
    />
</template>

<script setup lang="ts">


import {PropType, ref} from "vue";
import {ApiApi, Food, FoodSimple,  ShoppingListEntry, ShoppingListRecipe, Unit} from "@/openapi";
import {useShoppingStore} from "@/stores/ShoppingStore";
import {ErrorMessageType, useMessageStore} from "@/stores/MessageStore";
import Multiselect from "@vueform/multiselect";
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore";
import {foodMatchesText, splitIngredientInput} from "@/utils/ingredient_input_utils";

const props = defineProps({
    shoppingListRecipe: {type: {} as PropType<ShoppingListRecipe>, required: false},
    mealPlanId: {type: Number, required: false},
    loading: {type: Boolean, required: false},
})

const ingredientInput = ref('')
const ingredientInputIcon = ref('fa-solid fa-plus')

const ingredientModelInput = ref({} as Food)
const searchText = ref('')

// known units, required to tell units and foods apart, loaded once an amount is entered
const units = ref([] as Unit[])
let unitsRequest: Promise<void> | null = null

const loading = ref(false)

/**
 * add new ingredient from ingredient text input
 */
function addIngredient(amount: number, unit: Unit | null, food: Food|FoodSimple | null) {
    let sle = {
        amount: amount > 0 ? amount : 1,
        unit: unit,
        food: food,
        shoppingLists: useShoppingStore().shoppingLists.filter(sl => useUserPreferenceStore().deviceSettings.shopping_selected_shopping_lists.includes(sl.id))
    } as ShoppingListEntry

    if (props.mealPlanId) {
        sle.mealplanId = props.mealPlanId
    }

    useShoppingStore().createObject(sle, true).finally(() => {
        loading.value = false
    })
    ingredientInput.value = ''

    ingredientInputIcon.value = 'fa-solid fa-check'
    setTimeout(() => {
        ingredientInputIcon.value = 'fa-solid fa-plus'
    }, 1000)
}

function parseIngredient() {
    const api = new ApiApi()
    loading.value = true

    api.apiIngredientParserPostCreate({ingredientParserRequest: {ingredient: ingredientInput.value}}).then(r => {
        if (r.ingredient) {
            const unit = r.ingredient.unit
            if (unit && !units.value.some(u => u.id === unit.id)) {
                units.value.push(unit)
            }
            addIngredient(r.ingredient.amount, r.ingredient.unit, r.ingredient.food)
        }
    }).catch(err => {
        useMessageStore().addError(ErrorMessageType.CREATE_ERROR, err)
        loading.value = false
    })
}

// ----------- FUNCTIONS FOR TESTING MULTISELECT INPUT -------------

function createObject(object: any, select$: Multiselect) {
    ingredientInput.value = object['name']
    ingredientModelInput.value = {} as Food
    select$.close()
    select$.clearSearch()
    parseIngredient()
    return false
}

function selectObject(foodId: number, food: Food, select$: Multiselect) {
    //ingredientInput.value = food.name
    ingredientModelInput.value = {} as Food
    keepFocus(select$)
    // the multiselect clears its search before emitting select but search-change is only emitted afterwards, so this is still the entered text
    const text = searchText.value
    // the number is part of the name for foods like "7 Up"
    const isFoodName = text.trim() !== '' && food.name.toLowerCase().startsWith(text.trim().toLowerCase())
    const {amount, unit} = splitIngredientInput(text, units.value)
    if (isFoodName) {
        addIngredient(1, null, food)
    } else {
        addIngredient(amount ?? 1, unit, food)
    }
    return false
}

/**
 * decide if an option is shown for the entered text, ignores amount and unit
 */
function filterOption(option: any, query: string) {
    return option.__CREATE__ || foodMatchesText(option, splitIngredientInput(query, units.value).food)
}

/**
 * load all units (once)
 */
function loadUnits() {
    if (!unitsRequest) {
        unitsRequest = fetchUnits().catch((err: any) => {
            unitsRequest = null
            useMessageStore().addError(ErrorMessageType.FETCH_ERROR, err)
        })
    }
    return unitsRequest
}

async function fetchUnits() {
    const api = new ApiApi()
    const loadedUnits = [] as Unit[]
    let page = 1
    let hasNext = true
    while (hasNext) {
        const r = await api.apiUnitList({page: page++, pageSize: 200})
        loadedUnits.push(...r.results)
        hasNext = !!r.next
    }
    units.value = loadedUnits
}

/**
 * performs the API request to search for the selected input
 * @param query input to search for on the API
 */
async function search(query: string | null) {
    loading.value = true
    let api = new ApiApi()

    // units are only needed if the text starts with a number or fraction
    if (/^\s*\p{N}/u.test(query ?? '')) {
        await loadUnits()
    }

    return api.apiFoodList({query: splitIngredientInput(query ?? '', units.value).food, page: 1, pageSize: 25}).then(r => {
        return r.results
    }).catch((err: any) => {
        useMessageStore().addError(ErrorMessageType.FETCH_ERROR, err)
    }).finally(() => {
        loading.value = false
    })
}

</script>

<style src="@vueform/multiselect/themes/default.css"></style>
<!-- style can't be scoped (for whatever reason) -->
<style>
.material-multiselect {
    --ms-bg: rgba(210, 210, 210, 0.1);
    --ms-border-color: 0;
    --ms-border-color-active: 0;
    border-bottom: inset 1px rgba(50, 50, 50, 0.8);
    border-bottom-left-radius: 0;
    border-bottom-right-radius: 0;
}

.model-select--density-compact {
    --ms-line-height: 1.3;
}

.model-select--density-comfortable {
    --ms-line-height: 1.8;
}

.model-select--density-default {
    --ms-line-height: 2.3;
}


.multiselect-tag {
    background-color: #b98766 !important;
}

.z-3000 {
    z-index: 3000;
}
</style>
