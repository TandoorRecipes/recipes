import type {Food, Unit} from "@/openapi"
import {pluralString} from "./model_utils.ts"

const VULGAR_FRACTIONS: Record<string, number> = {
    '¼': 1 / 4, '½': 1 / 2, '¾': 3 / 4, '⅐': 1 / 7, '⅑': 1 / 9, '⅒': 1 / 10, '⅓': 1 / 3, '⅔': 2 / 3, '⅕': 1 / 5, '⅖': 2 / 5,
    '⅗': 3 / 5, '⅘': 4 / 5, '⅙': 1 / 6, '⅚': 5 / 6, '⅛': 1 / 8, '⅜': 3 / 8, '⅝': 5 / 8, '⅞': 7 / 8,
}
const FRACTION = `(?:\\d+/\\d+|[${Object.keys(VULGAR_FRACTIONS).join('')}])`
// fraction with optional whole number (1/2, 1 1/2, 1½) or a plain/decimal number (3, 0.5, 0,5)
const AMOUNT_PATTERN = new RegExp(`^(?:(?:(\\d+)\\s+)?(${FRACTION})|(\\d+)([${Object.keys(VULGAR_FRACTIONS).join('')}])|(\\d+(?:[.,]\\d+)?))(?=\\s|\\p{L})`, 'u')

export type IngredientInput = {
    amount: number | null,
    unit: Unit | null,
    food: string,
}

/**
 * split text like "500 g flour" into amount, unit and food without creating anything on the server (as the ingredient parser API does)
 * only known units are recognized, everything else following the amount is considered part of the food
 * @param text text entered by the user, may be incomplete
 * @param units known units
 */
export function splitIngredientInput(text: string, units: Unit[]): IngredientInput {
    const input = text.trimStart()
    const noAmount = {amount: null, unit: null, food: input.trim()}

    const match = input.match(AMOUNT_PATTERN)
    if (!match) {
        return noAmount
    }

    const amount = match[5] !== undefined
        ? parseFloat(match[5].replace(',', '.'))
        : parseInt(match[1] ?? match[3] ?? '0') + parseFraction((match[2] ?? match[4])!)
    if (!Number.isFinite(amount)) {
        return noAmount
    }

    const rest = input.slice(match[0].length)
    // a unit must be followed by a space, otherwise it might still be the beginning of the food
    const unitMatch = rest.match(/^\s*(\S+)\s+(.*)$/)
    const unit = unitMatch ? findUnit(unitMatch[1]!, units) : undefined
    if (unitMatch && unit) {
        return {amount: amount, unit: unit, food: unitMatch[2]!.trim()}
    }

    // without a space and a known unit the number is part of the name (e.g. 7up)
    return /^\s/.test(rest) ? {amount: amount, unit: null, food: rest.trim()} : noAmount
}

/**
 * determine amount and unit to use when the given food is selected for the entered text
 * amount is null if none was entered or the number is part of the food name (e.g. "7 Up")
 */
export function resolveFoodInput(food: Pick<Food, 'name'>, text: string, units: Unit[]): Omit<IngredientInput, 'food'> {
    const enteredText = text.trim().toLowerCase()
    const isFoodName = enteredText !== '' && food.name.toLowerCase().startsWith(enteredText)
    const {amount, unit} = splitIngredientInput(text, units)
    return isFoodName || !amount ? {amount: null, unit: null} : {amount, unit}
}

/**
 * label for a suggested food including the entered amount and unit, using plural names where the amount requires it
 * @param formatAmount function to format the amount for display
 */
export function foodOptionLabel(food: Pick<Food, 'name' | 'pluralName'>, text: string, units: Unit[], formatAmount: (amount: number) => string): string {
    const {amount, unit} = resolveFoodInput(food, text, units)
    if (amount === null) {
        return food.name
    }
    return [formatAmount(amount), unit ? pluralString(unit, amount) : '', pluralString(food, amount)].filter(Boolean).join(' ')
}

/**
 * check if the singular or plural name of a food contains the given text, ignoring case and diacritics
 */
export function foodMatchesText(food: Pick<Food, 'name' | 'pluralName'>, text: string): boolean {
    return [food.name, food.pluralName].some(name => name != null && normalize(name).includes(normalize(text)))
}

function parseFraction(text: string): number {
    const [numerator, denominator] = text.split('/')
    return VULGAR_FRACTIONS[text] ?? parseInt(numerator!) / parseInt(denominator!)
}

function findUnit(name: string, units: Unit[]): Unit | undefined {
    const lowerName = name.toLowerCase()
    return units.find(u => u.name === name || u.pluralName === name)
        ?? units.find(u => u.name.toLowerCase() === lowerName || u.pluralName?.toLowerCase() === lowerName)
}

function normalize(text: string): string {
    return text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().trim()
}
