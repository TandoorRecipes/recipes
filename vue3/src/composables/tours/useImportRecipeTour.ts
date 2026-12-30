import {useTour} from "./useTour"
import {useI18n} from "vue-i18n"
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore"

const addButtonSelector = '[data-tour="nav-add"]'
const importRecipeSelector = '[data-tour="nav-add-import-recipe"]'
const urlImportSelector = '[data-tour="import-url"]'
const aiImportSelector = '[data-tour="import-ai"]'
const appImportSelector = '[data-tour="import-app"]'
const bookmarkletImportSelector = '[data-tour="import-bookmarklet"]'

export function useImportRecipeTour() {
    const {t} = useI18n()
    const userPreferenceStore = useUserPreferenceStore()
    return useTour(({advanceWhenVisible, advanceOnNavigation}) => [
        {
            element: addButtonSelector,
            ...advanceWhenVisible(importRecipeSelector),
            popover: {
                title: t("Import"),
                description: t("Tour_ImportRecipe_QuickCreation_Description"),
                showButtons: ["close"],
            },
        },
        {
            element: importRecipeSelector,
            ...advanceOnNavigation({
                to: {name: "RecipeImportPage", params: {}},
                waitFor: urlImportSelector,
            }),
            popover: {
                title: t("Tour_ImportRecipe_Import_Title"),
                description: t("Tour_ImportRecipe_Import_Description"),
                showButtons: ["close"],
            },
        },
        {
            element: urlImportSelector,
            popover: {
                title: t("Tour_ImportRecipe_Url_Title"),
                description: t("Tour_ImportRecipe_Url_Description"),
                showButtons: ["close", "next"],
            },
        },
        ...(userPreferenceStore.activeSpace.aiEnabled ? [{
            element: aiImportSelector,
            popover: {
                title: t("Tour_ImportRecipe_AI_Title"),
                description: t("Tour_ImportRecipe_AI_Description"),
                showButtons: ["close", "next", ] as ("close" | "next" | "finish")[],
            },
        }] : []),
        {
            element: appImportSelector,
            popover: {
                title: t("Tour_ImportRecipe_App_Title"),
                description: t("Tour_ImportRecipe_App_Description"),
                showButtons: ["close", "next"],
            },
        },
        {
            element: bookmarkletImportSelector,
            popover: {
                title: t("Tour_ImportRecipe_Bookmarklet_Title"),
                description: t("Tour_ImportRecipe_Bookmarklet_Description"),
                showButtons: ["close", "next"],
            },
        },
    ], {
        name: t("Import Recipe"),
        icon: "$import",
        isFinished: () => !!userPreferenceStore.userSettings.tourImportRecipe,
        onFinished: () => {
            userPreferenceStore.userSettings.tourImportRecipe = true
            userPreferenceStore.updateUserSettings(true)
        },
        onReset: () => {
            userPreferenceStore.userSettings.tourImportRecipe = false
            userPreferenceStore.updateUserSettings(true)
        },
    })
}