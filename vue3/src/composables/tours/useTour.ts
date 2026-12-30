import {driver, type AllowedButtons, type Config, type DriveStep, type Driver, type Popover} from "driver.js"
import "driver.js/dist/driver.css"
import "./tour.css"
import {useRouter, type RouteLocationRaw} from "vue-router"
import {useI18n} from "vue-i18n"
import {useUserPreferenceStore} from "@/stores/UserPreferenceStore"
import {useCreateRecipeTour} from "./useCreateRecipeTour"
import {useImportRecipeTour} from "./useImportRecipeTour"
import {useManageSpaceTour} from "./useManageSpaceTour"

/** Step lifecycle hooks returned by the step helpers, meant to be spread into a `DriveStep`. */
type TourStepCallbacks = Pick<DriveStep, "onHighlighted" | "onDeselected">

/** Describes a navigation the user is expected to trigger from a tour step. */
type NavigationStepOptions = {
    /** route the click on the highlighted element is expected to navigate to */
    to: RouteLocationRaw
    /** selector of an element on the target page; the tour advances once it exists */
    waitFor: string
}

/** Helpers passed to the `buildSteps` callback of {@link useTour} to create interactive steps. */
type TourStepHelpers = {
    advanceWhenVisible: (selector: string) => TourStepCallbacks
    advanceOnNavigation: (options: NavigationStepOptions) => TourStepCallbacks
}

/** Buttons supported by tours: the driver.js buttons plus a custom "finish" button that ends the tour on any step. */
type TourButton = AllowedButtons | "finish"

/** driver.js popover whose `showButtons` may also contain "finish". */
type TourPopover = Omit<Popover, "showButtons"> & {
    showButtons?: TourButton[]
}

/** driver.js step whose popover may also show the "finish" button. */
export type TourStep = Omit<DriveStep, "popover"> & {
    popover?: TourPopover
}

/** driver.js config that tours may override; `showButtons` may also contain "finish". */
type TourConfig = Omit<Config, "steps" | "onPopoverRender" | "onDestroyed" | "showButtons"> & {
    /** Display name shown in the tour list. */
    name: string
    /** Icon shown beside the tour name in the tour list. */
    icon?: string
    /** Whether the user has already completed this tour. */
    isFinished: () => boolean
    /** default buttons for all steps, a step's own `showButtons` takes precedence */
    showButtons?: TourButton[]
    /** Label for the custom finish button and the final step's done button. */
    finishBtnText?: string
    /** Updates the tour's completion state locally without persisting it. */
    setFinished: (finished: boolean) => void
}

/** Public interface shared by the tour list and tour management actions. */
export type Tour = {
    name: string
    icon?: string
    isFinished: () => boolean
    startTour: () => void
    finishTour: (persist?: boolean) => void
    resetTour: (persist?: boolean) => void
}

/** renders the popover of a step, receives whether the custom finish button should be shown */
type PopoverRenderer = (popover: PopoverDOM, options: PopoverRenderOptions, showFinish: boolean) => void
type PopoverDOM = Parameters<NonNullable<Config["onPopoverRender"]>>[0]
type PopoverRenderOptions = Parameters<NonNullable<Config["onPopoverRender"]>>[1]

/**
 * Removes the custom "finish" entry from a button list so it can be passed to driver.js.
 *
 * @param buttons button list possibly containing "finish"
 * @returns the driver.js buttons and whether "finish" was requested (undefined if no list was given)
 */
function splitButtons(buttons: TourButton[] | undefined): {showButtons: AllowedButtons[] | undefined, showFinish: boolean | undefined} {
    if (!buttons) return {showButtons: undefined, showFinish: undefined}
    return {
        showButtons: buttons.filter((button): button is AllowedButtons => button !== "finish"),
        showFinish: buttons.includes("finish"),
    }
}

/**
 * Converts a tour step into a driver.js step by removing the "finish" button from `showButtons` and binding
 * the step's finish button setting to its own popover render hook.
 * The setting is bound per step because driver.js may not have updated its active step yet while rendering the popover.
 *
 * @param step tour step definition
 * @param render shared popover renderer
 * @param defaultShowFinish tour-wide default, used if the step does not define its own buttons
 * @param isLastStep whether the step is the last one (its done button already finishes the tour)
 * @returns step that can be passed to driver.js
 */
function toDriveStep(step: TourStep, render: PopoverRenderer, defaultShowFinish: boolean, isLastStep: boolean): DriveStep {
    if (!step.popover) return step as DriveStep
    const {showButtons, showFinish} = splitButtons(step.popover.showButtons)
    const stepOnPopoverRender = step.popover.onPopoverRender
    const requestsFinish = showFinish ?? defaultShowFinish
    const shouldShowFinish = !isLastStep && requestsFinish
    // on the last step driver.js renders its next button as the done button, use it as the finish button
    const driverButtons = isLastStep && showFinish && showButtons && !showButtons.includes("next") ? [...showButtons, "next" as const] : showButtons
    return {
        ...step,
        popover: {
            ...step.popover,
            showButtons: driverButtons,
            onPopoverRender: (popover, options) => {
                render(popover, options, shouldShowFinish)
                stepOnPopoverRender?.(popover, options)
            },
        },
    }
}

/**
 * Waits until an element matching the selector exists in the DOM.
 * Useful after route changes, when the target page is rendered asynchronously.
 *
 * @param selector CSS selector of the element to wait for
 * @param timeout time in ms after which the promise is rejected
 * @returns promise resolving with the found element
 */
function waitFor(selector: string, timeout = 5000): Promise<Element> {
    return new Promise((resolve, reject) => {
        // element might already be rendered, no need to observe anything
        const existing = document.querySelector(selector)
        if (existing) {
            resolve(existing)
            return
        }

        // re-check on every DOM change until the element shows up
        const observer = new MutationObserver(() => {
            const found = document.querySelector(selector)
            if (found) {
                cleanup()
                resolve(found)
            }
        })
        // give up after the timeout so the tour does not hang forever
        const timeoutId = window.setTimeout(() => {
            cleanup()
            reject(new Error(`Tour target ${selector} not found`))
        }, timeout)

        function cleanup() {
            observer.disconnect()
            window.clearTimeout(timeoutId)
        }

        observer.observe(document.body, {childList: true, subtree: true})
    })
}

/**
 * Calls the callback once an element matching the selector is in the DOM and visible
 * (e.g. when the user opens a menu that contains the element).
 *
 * @param selector CSS selector of the element to watch for
 * @param callback called exactly once when the element becomes visible
 * @returns function to stop observing before the callback was called
 */
function observeUntilVisible(selector: string, callback: () => void): () => void {
    // guards against the callback firing after stop() was called (e.g. from a pending microtask)
    let active = true
    const observer = new MutationObserver(check)

    function stop() {
        active = false
        observer.disconnect()
    }

    function check() {
        if (!active) return
        const element = document.querySelector(selector)
        if (element && isVisible(element)) {
            stop()
            callback()
        }
    }

    // attributes are observed too because menus are often toggled via style/class changes instead of DOM insertion
    observer.observe(document.body, {childList: true, subtree: true, attributes: true})
    // run an initial check in case the element is already visible
    queueMicrotask(check)
    return stop
}

/**
 * Checks if an element is attached to the document and actually rendered (not `display: none`).
 *
 * @param element element to check
 * @returns true if the element is visible on the page
 */
function isVisible(element: Element): boolean {
    return element.isConnected && element.getClientRects().length > 0
}

/**
 * Generic composable for product tours based on driver.js.
 *
 * Handles everything that is shared between tours:
 * - default driver config and Vuetify theme styling of the popover
 * - cleanup of observers/listeners created by the steps
 * - closing the tour when the user navigates away from it
 * - advancing the tour when the user performs an expected action (open a menu, navigate to a page)
 *
 * @example
 * export function useMyTour() {
 *     return useTour(({advanceWhenVisible, advanceOnNavigation}) => [
 *         {element: '[data-tour="menu"]', ...advanceWhenVisible('[data-tour="menu-item"]'), popover: {...}},
 *         {element: '[data-tour="menu-item"]', ...advanceOnNavigation({to: {name: 'Page'}, waitFor: '[data-tour="field"]'}), popover: {...}},
 *         {element: '[data-tour="field"]', popover: {...}},
 *     ])
 * }
 *
 * @param buildSteps callback returning the tour steps, receives helpers to create interactive steps
 * @param config optional driver.js config overriding the defaults
 * @returns tour metadata and controls
 */
export function useTour(buildSteps: (helpers: TourStepHelpers) => TourStep[], config: TourConfig): Tour {
    // must be called during setup, that's why it is not inside startTour
    const router = useRouter()
    const {t} = useI18n()
    const userPreferenceStore = useUserPreferenceStore()
    let tour: Driver | undefined
    let finished = false
    let persistOnFinish = true
    let removeAfterEach: (() => void) | undefined
    // navigation that was triggered by the user from within the tour and should not close it
    let expectedNavigation: (NavigationStepOptions & {stepIndex: number | undefined}) | undefined
    // all pending cleanups of the steps, executed when the tour is destroyed
    const cleanups = new Set<() => void>()

    /**
     * Registers a cleanup function that is run when the tour is destroyed.
     *
     * @param cleanup function releasing observers, listeners, timers, ...
     * @returns dispose function that runs the cleanup early (at most once) and unregisters it
     */
    function registerCleanup(cleanup: () => void): () => void {
        let active = true
        const dispose = () => {
            // make sure the cleanup only runs once, no matter if called by the step or on destroy
            if (!active) return
            active = false
            cleanups.delete(dispose)
            cleanup()
        }
        cleanups.add(dispose)
        return dispose
    }

    /**
     * Checks if a route points to the same location as the given target.
     *
     * @param route route to check (e.g. the current route or the `to` route of a navigation)
     * @param target route location to compare against
     * @returns true if both resolve to the same full path
     */
    function routeMatches(route: {fullPath: string}, target: RouteLocationRaw): boolean {
        return router.resolve(target).fullPath === route.fullPath
    }

    /**
     * Creates the helpers passed to `buildSteps`. Each helper returns `onHighlighted`/`onDeselected`
     * hooks that are spread into a step definition.
     */
    function createStepHelpers(): TourStepHelpers {
        return {
            /**
             * Moves to the next step once the given element becomes visible.
             * Used to wait for the user to perform an action, e.g. opening a menu.
             *
             * @param selector CSS selector of the element that has to become visible
             */
            advanceWhenVisible(selector) {
                let dispose = () => {}
                return {
                    onHighlighted: (_element, _step, options) => {
                        // stop a possibly still running observer from a previous highlight of this step
                        dispose()
                        // remember the step so we don't advance if the tour already moved on
                        const stepIndex = options.index ?? tour?.getActiveIndex()
                        dispose = registerCleanup(observeUntilVisible(selector, () => {
                            if (tour?.isActive() && tour.getActiveIndex() === stepIndex) tour.moveNext()
                        }))
                    },
                    onDeselected: () => dispose(),
                }
            },
            /**
             * Waits for the user to click the highlighted element, which navigates to another route.
             * Once the target page shows the `waitFor` element the tour moves to the next step.
             * If the highlighted element disappears without navigating (e.g. the user closed the menu)
             * the tour goes back to the previous step.
             *
             * @param navigation expected target route and the element to wait for on that page
             */
            advanceOnNavigation(navigation) {
                let dispose = () => {}
                return {
                    onHighlighted: (element, _step, options) => {
                        if (!element) return
                        dispose()
                        const stepIndex = options.index ?? tour?.getActiveIndex()

                        // mark the upcoming navigation as expected so the afterEach guard does not close the tour
                        const clickHandler = () => {
                            expectedNavigation = {...navigation, stepIndex}
                        }

                        // detect the element disappearing (e.g. menu closed without selecting the item)
                        let removalTimer: number | undefined
                        const observer = new MutationObserver(() => {
                            if (!isVisible(element) && removalTimer === undefined) {
                                // defer the check so a click on the element can register the navigation first
                                removalTimer = window.setTimeout(() => {
                                    removalTimer = undefined
                                    const currentRoute = router.currentRoute.value
                                    const activeTour = tour
                                    // only go back if the element is really gone, no navigation is pending/done and the tour is still on this step
                                    if (!isVisible(element) && !expectedNavigation && !routeMatches(currentRoute, navigation.to)
                                        && activeTour && activeTour.getActiveIndex() === stepIndex) {
                                        activeTour.movePrevious()
                                    }
                                }, 0)
                            }
                        })

                        // capture phase so the handler runs before the router link handles the click
                        element.addEventListener("click", clickHandler, {capture: true, once: true})
                        observer.observe(document.body, {childList: true, subtree: true, attributes: true})
                        dispose = registerCleanup(() => {
                            observer.disconnect()
                            if (removalTimer !== undefined) window.clearTimeout(removalTimer)
                            element.removeEventListener("click", clickHandler, true)
                        })
                    },
                    onDeselected: () => dispose(),
                }
            },
        }
    }

    /**
     * Starts the tour from the first step. A tour that is already running is destroyed first.
     */
    function startTour() {
        finished = false
        persistOnFinish = true
        tour?.destroy()
        expectedNavigation = undefined
        const {
            finishBtnText = t("Finish"),
            nextBtnText = t("Next"),
            prevBtnText = t("Back"),
            progressText = t("Tour_Progress", {current: "{{current}}", total: "{{total}}"}),
            showButtons: configButtons,
            setFinished,
            icon,
            onNextClick: configuredOnNextClick,
            onDoneClick: configuredOnDoneClick,
            ...driverConfig
        } = config
        const {showButtons: defaultButtons, showFinish: defaultShowFinish = false} = splitButtons(configButtons)
        const renderPopover: PopoverRenderer = (popover, options, showFinish) => {
            // the popover is appended to body, outside of the Vuetify app, so it does not get the theme CSS variables
            // copy the active theme class (v-theme--light / v-theme--dark) to the popover
            const app = document.querySelector(".v-application")
            const themeClass = app && Array.from(app.classList).find((className) => className.startsWith("v-theme--"))
            if (themeClass) popover.wrapper.classList.add(themeClass)

            // "finish" is not a driver.js button, so it is added manually if the step (or the tour default) requests it
            // remove a button left over from a previous step first, the popover DOM may be reused between steps
            popover.footerButtons.querySelectorAll(".driver-popover-finish-btn").forEach((button) => button.remove())
            if (!showFinish) return

            // Reuse Driver.js's next-button classes so the custom control matches its built-in buttons.
            const finishButton = document.createElement("button")
            finishButton.type = "button"
            finishButton.className = `${popover.nextButton.className} driver-popover-finish-btn`
            finishButton.textContent = finishBtnText
            finishButton.addEventListener("click", () => {
                finished = true
                options.driver.destroy()
            })
            popover.footerButtons.append(finishButton)
            popover.footer.style.display = "flex"
        }
        const steps = buildSteps(createStepHelpers())
        tour = driver({
            // defaults, can be overridden by the config of the specific tour
            showProgress: true,
            allowClose: true,
            allowKeyboardControl: false,
            overlayClickBehavior: "none",
            ...driverConfig,
            ...(defaultButtons ? {showButtons: defaultButtons} : {}),
            nextBtnText,
            prevBtnText,
            progressText,
            doneBtnText: driverConfig.doneBtnText ?? finishBtnText,
            // always keep the tandoor-tour class used by tour.css for theming
            popoverClass: ["tandoor-tour", config.popoverClass].filter(Boolean).join(" "),
            onNextClick: (element, step, options) => {
                if (options.driver.isLastStep()) finished = true
                if (configuredOnNextClick) configuredOnNextClick(element, step, options)
                else options.driver.moveNext()
            },
            onDoneClick: (element, step, options) => {
                finished = true
                if (configuredOnDoneClick) configuredOnDoneClick(element, step, options)
                else options.driver.moveNext()
            },
            onDestroyed: () => {
                // release everything the steps and the router guard registered
                for (const cleanup of Array.from(cleanups)) cleanup()
                removeAfterEach?.()
                removeAfterEach = undefined
                expectedNavigation = undefined
                if (finished) {
                    setFinished(true)
                    if (persistOnFinish) userPreferenceStore.updateUserSettings(true)
                }
                finished = false
                persistOnFinish = true
            },
            steps: steps.map((step, index) => toDriveStep(step, renderPopover, defaultShowFinish, index === steps.length - 1)),
        })

        // react to route changes while the tour is running
        removeAfterEach = router.afterEach(async (to, _from, failure) => {
            // capture current state, it may change while awaiting below
            const navigation = expectedNavigation
            const activeTour = tour

            // navigation was aborted/cancelled: go back a step if the highlighted element is gone (e.g. menu closed)
            if (failure) {
                expectedNavigation = undefined
                if (navigation && activeTour && activeTour.getActiveIndex() === navigation.stepIndex) {
                    const activeElement = activeTour.getActiveElement()
                    if (!activeElement || !isVisible(activeElement)) activeTour.movePrevious()
                }
                return
            }

            if (!activeTour?.isActive()) return

            // navigation triggered by the tour step: wait for the target page and continue with the next step
            if (navigation && routeMatches(to, navigation.to) && activeTour.getActiveIndex() === navigation.stepIndex) {
                expectedNavigation = undefined
                try {
                    await waitFor(navigation.waitFor)
                    // only advance if this tour is still the active one and has not moved in the meantime
                    if (tour === activeTour && activeTour.isActive() && activeTour.getActiveIndex() === navigation.stepIndex) activeTour.moveNext()
                } catch {
                    // target element never appeared, the tour can't continue
                    if (tour === activeTour) activeTour.destroy()
                }
                return
            }

            // any other navigation means the user left the tour, so close it
            if (to.path === _from.path) return
            expectedNavigation = undefined
            activeTour.destroy()
        })
        tour.drive()
    }

    function finishTour(persist = true) {
        config.setFinished(true)
        if (tour?.isActive()) {
            finished = true
            persistOnFinish = persist
            tour.destroy()
        } else {
            if (persist) userPreferenceStore.updateUserSettings(true)
        }
    }

    function resetTour(persist = true) {
        config.setFinished(false)
        if (tour?.isActive()) {
            finished = false
            tour.destroy()
        }
        if (persist) userPreferenceStore.updateUserSettings(true)
    }

    return {name: config.name, icon: config.icon, isFinished: config.isFinished, startTour, finishTour, resetTour}
}

/** Returns the tours available in the product and helpers to update their completion states in bulk. */
export function useAllTours() {
    const userPreferenceStore = useUserPreferenceStore()
    const tours: Tour[] = [useCreateRecipeTour(), useImportRecipeTour(), useManageSpaceTour()]

    function finishAllTours() {
        const unfinishedTours = tours.filter((tour) => !tour.isFinished())
        if (!unfinishedTours.length) return
        unfinishedTours.forEach((tour) => tour.finishTour(false))
        userPreferenceStore.updateUserSettings(true)
    }

    function allToursFinished() {
        return tours.every((tour) => tour.isFinished())
    }

    function resetAllTours() {
        const finishedTours = tours.filter((tour) => tour.isFinished())
        if (!finishedTours.length) return
        finishedTours.forEach((tour) => tour.resetTour(false))
        userPreferenceStore.updateUserSettings(true)
    }

    return {tours, allToursFinished, finishAllTours, resetAllTours}
}
