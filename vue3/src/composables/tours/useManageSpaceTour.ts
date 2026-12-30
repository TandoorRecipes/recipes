import {useTour, type TourStep} from "./useTour"
import {useI18n} from "vue-i18n"
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore"
import {TInviteLink} from "@/types/Models"
import {useDisplay} from "vuetify"

const menuSelector = '[data-tour="nav-menu"]'
const databaseSelector = '[data-tour="nav-database"]'
const spaceSectionSelector = '[data-tour="database-space"]'
const householdCardSelector = '[data-tour="database-model-Household"]'
const householdListSelector = '[data-tour="model-list-Household"]'
const inviteCardSelector = '[data-tour="database-model-InviteLink"]'
const inviteListSelector = '[data-tour="model-list-InviteLink"]'
const membersCardSelector = '[data-tour="database-model-UserSpace"]'
const membersListSelector = '[data-tour="model-list-UserSpace"]'

export function useManageSpaceTour() {
    const {t} = useI18n()
    const userPreferenceStore = useUserPreferenceStore()
    const {lgAndUp} = useDisplay()
    return useTour(({advanceWhenVisible, advanceOnNavigation}) => {
        function databaseSteps(options: {
            cardSelector: string
            model: string
            listSelector: string
            cardTitle: string
            cardDescription: string
            listTitle: string
            listDescription: string
            includeSpaceSection?: boolean
        }): TourStep[] {
            const steps: TourStep[] = []

            if (!lgAndUp.value) {
                steps.push({
                    element: menuSelector,
                    ...advanceWhenVisible(databaseSelector),
                    popover: {
                        title: t("Tour_ManageSpace_Menu_Title"),
                        description: t("Tour_ManageSpace_Menu_Description"),
                        showButtons: ["close"],
                    },
                })
            }

            steps.push({
                element: databaseSelector,
                ...advanceOnNavigation({
                    to: {name: "DatabasePage", params: {}},
                    waitFor: options.includeSpaceSection ? spaceSectionSelector : options.cardSelector,
                }),
                popover: {
                    title: t("Tour_ManageSpace_Database_Title"),
                    description: t("Tour_ManageSpace_Database_Description"),
                    showButtons: ["close"],
                },
            })

            if (options.includeSpaceSection) {
                steps.push({
                    element: spaceSectionSelector,
                    popover: {
                        title: t("Tour_ManageSpace_SpaceSection_Title"),
                        description: t("Tour_ManageSpace_SpaceSection_Description"),
                        showButtons: ["close", "next"],
                    },
                })
            }

            steps.push(
                {
                    element: options.cardSelector,
                    ...advanceOnNavigation({
                        to: {name: "ModelListPage", params: {model: options.model}},
                        waitFor: options.listSelector,
                    }),
                    popover: {
                        title: options.cardTitle,
                        description: options.cardDescription,
                        showButtons: ["close"],
                    },
                },
                {
                    element: options.listSelector,
                    popover: {
                        title: options.listTitle,
                        description: options.listDescription,
                        showButtons: options.model === "UserSpace" ? ["close", "finish"] : ["close", "next"],
                    },
                },
            )

            return steps
        }

        return [
            ...databaseSteps({
                cardSelector: householdCardSelector,
                model: "Household",
                listSelector: householdListSelector,
                cardTitle: t("Tour_ManageSpace_HouseholdCard_Title"),
                cardDescription: t("Tour_ManageSpace_HouseholdCard_Description"),
                listTitle: t("Tour_ManageSpace_HouseholdList_Title"),
                listDescription: t("Tour_ManageSpace_HouseholdList_Description"),
                includeSpaceSection: true,
            }),
            ...databaseSteps({
                cardSelector: inviteCardSelector,
                model: "InviteLink",
                listSelector: inviteListSelector,
                cardTitle: t("Tour_ManageSpace_InviteCard_Title"),
                cardDescription: t("Tour_ManageSpace_InviteCard_Description"),
                listTitle: t("Tour_ManageSpace_InviteList_Title"),
                listDescription: t("Tour_ManageSpace_InviteList_Description"),
            }),
            ...databaseSteps({
                cardSelector: membersCardSelector,
                model: "UserSpace",
                listSelector: membersListSelector,
                cardTitle: t("Tour_ManageSpace_MembersCard_Title"),
                cardDescription: t("Tour_ManageSpace_MembersCard_Description"),
                listTitle: t("Tour_ManageSpace_Members_Title"),
                listDescription: t("Tour_ManageSpace_Members_Description"),
            }),
        ]
    }, {
        name: t("Tour_ManageSpace_Name"),
        icon: TInviteLink.icon,
        isFinished: () => !!userPreferenceStore.userSettings.tourInviteUser,
        setFinished: (finished: boolean) => {
            userPreferenceStore.userSettings.tourInviteUser = finished
        },
    })
}