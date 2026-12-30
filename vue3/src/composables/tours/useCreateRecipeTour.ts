import {useTour} from "./useTour"
import {useI18n} from "vue-i18n"
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore"

const addButtonSelector = '[data-tour="nav-add"]'
const createRecipeSelector = '[data-tour="nav-add-create-recipe"]'
const recipeNameSelector = '[data-tour="recipe-name"]'
const recipeServingsSelector = '[data-tour="recipe-servings"]'
const recipeStepsSelector = '[data-tour="recipe-steps"]'
const recipeIngredientsSelector = '[data-tour="recipe-ingredients"]'
const recipeInstructionsSelector = '[data-tour="recipe-instructions"]'

export function useCreateRecipeTour() {
    const {t} = useI18n()
    const userPreferenceStore = useUserPreferenceStore()
    return useTour(({advanceWhenVisible, advanceOnNavigation}) => [
        {
            element: addButtonSelector,
            ...advanceWhenVisible(createRecipeSelector),
            popover: {
                title: t("Tour_CreateRecipe_QuickCreation_Title"),
                description: t("Tour_CreateRecipe_QuickCreation_Description"),
                showButtons: ["close"],
            },
        },
        {
            element: createRecipeSelector,
            ...advanceOnNavigation({
                to: {name: "ModelEditPage", params: {model: "recipe"}},
                waitFor: recipeNameSelector,
            }),
            popover: {
                title: t("Tour_CreateRecipe_CreateRecipe_Title"),
                description: t("Tour_CreateRecipe_CreateRecipe_Description"),
                showButtons: ["close"],
            },
        },
        {
            element: recipeNameSelector,
            popover: {
                title: t("Tour_CreateRecipe_RecipeName_Title"),
                description: t("Tour_CreateRecipe_RecipeName_Description"),
                showButtons: ["close", "next"],
            },
        },
        {
            element: recipeServingsSelector,
            popover: {
                title: t("Servings"),
                description: t("Tour_CreateRecipe_RecipeServings_Description"),
                showButtons: ["close", "next"],
            },
        },
        {
            element: recipeStepsSelector,
            ...advanceWhenVisible(recipeIngredientsSelector),
            popover: {
                title: t("Tour_CreateRecipe_Steps_Title"),
                description: t("Tour_CreateRecipe_Steps_Description"),
                showButtons: ["close"],
            },
        },
        {
            element: recipeIngredientsSelector,
            popover: {
                title: t("Ingredients"),
                description: t("Tour_CreateRecipe_Ingredients_Description"),
                showButtons: ["close", "next"],
            },
        },
        {
            element: recipeInstructionsSelector,
            popover: {
                title: t("Tour_CreateRecipe_Instructions_Title"),
                description: t("Tour_CreateRecipe_Instructions_Description"),
                showButtons: ["close", "next", "finish"],
            },
        },
    ], {
        name: t("Create Recipe"),
        icon: "$recipes",
        isFinished: () => !!userPreferenceStore.userSettings.tourCreateRecipe,
        onFinished: () => {
            userPreferenceStore.userSettings.tourCreateRecipe = true
            userPreferenceStore.updateUserSettings(true)
        },
        onReset: () => {
            userPreferenceStore.userSettings.tourCreateRecipe = false
            userPreferenceStore.updateUserSettings(true)
        },
    })
}