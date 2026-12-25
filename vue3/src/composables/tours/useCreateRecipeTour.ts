import {useTour} from "./useTour"

const addButtonSelector = '[data-tour="nav-add"]'
const createRecipeSelector = '[data-tour="nav-add-create-recipe"]'
const recipeNameSelector = '[data-tour="recipe-name"]'
const recipeStepsSelector = '[data-tour="recipe-steps"]'
const recipeIngredientsSelector = '[data-tour="recipe-ingredients"]'
const recipeInstructionsSelector = '[data-tour="recipe-instructions"]'

export function useCreateRecipeTour() {
    return useTour(({advanceWhenVisible, advanceOnNavigation}) => [
        {
            element: addButtonSelector,
            ...advanceWhenVisible(createRecipeSelector),
            popover: {
                title: "Quick Creation",
                description: "Create or import a recipe from anywhere by using the plus button.",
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
                title: "Create a recipe",
                description: "Select Create recipe to write down your first recipe.",
                showButtons: ["close"],
            },
        },
        {
            element: recipeNameSelector,
            popover: {
                title: "Recipe name",
                description: "Only the name is mandatory for a recipe. All other fields are optional. Give your recipe a name and continue.",
                showButtons: ["close", "next"],
            },
        },
        {
            element: recipeStepsSelector,
            ...advanceWhenVisible(recipeIngredientsSelector),
            popover: {
                title: "Steps",
                description: "Each recipe consists of one or more steps. These steps contain the ingredients and instructions. Click on steps to continue.",
                showButtons: ["close"],
            },
        },
        {
            element: recipeIngredientsSelector,
            popover: {
                title: "Ingredients",
                description: "Ingredients are split into their amount, the unit and the food used. They can also contain notes or act as a header in a long list of ingredients.",
                showButtons: ["close", "next"],
            },
        },
         {
            element: recipeInstructionsSelector,
            popover: {
                title: "Instructions",
                description: "Describe what is done in the step. You can use formatting for lists and emphasis. You can also use templates to scale numbers in the text according to the servings selected in the recipe view.",
                showButtons: ["close", "next", "finish"],
            },
        },
    ])
}