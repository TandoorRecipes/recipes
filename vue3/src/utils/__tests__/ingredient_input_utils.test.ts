import {test} from "node:test"
import assert from "node:assert/strict"
import {foodMatchesText, foodOptionLabel, resolveFoodInput, splitIngredientInput} from "../ingredient_input_utils.ts"

const gram = {id: 1, name: 'g', pluralName: null}
const pack = {id: 2, name: 'Packung', pluralName: 'Packungen'}
const tablespace = {id: 3, name: 'T'}
const teaspoon = {id: 4, name: 't'}
const units = [gram, pack, tablespace, teaspoon]

const cases: [string, number | null, object | null, string][] = [
    // no amount
    ['', null, null, ''],
    ['Mehl', null, null, 'Mehl'],
    ['g Mehl', null, null, 'g Mehl'],
    // amount only
    ['3 Eier', 3, null, 'Eier'],
    ['  3   Eier ', 3, null, 'Eier'],
    ['3 ', 3, null, ''],
    // amount and unit
    ['500 g Mehl', 500, gram, 'Mehl'],
    ['500g Mehl', 500, gram, 'Mehl'],
    ['500 G Mehl', 500, gram, 'Mehl'],
    ['500 g ', 500, gram, ''],
    ['2 Packungen Milch', 2, pack, 'Milch'],
    ['2 g Mehl Type 405', 2, gram, 'Mehl Type 405'],
    // exact unit name wins over case-insensitive match
    ['1 t Salz', 1, teaspoon, 'Salz'],
    ['1 T Salz', 1, tablespace, 'Salz'],
    // words that are not a known unit belong to the food
    ['2 rote Zwiebeln', 2, null, 'rote Zwiebeln'],
    // a unit still being typed could just as well be the food
    ['500 g', 500, null, 'g'],
    // number formats
    ['0,5 g Mehl', 0.5, gram, 'Mehl'],
    ['0.5 g Mehl', 0.5, gram, 'Mehl'],
    ['1/2 g Mehl', 0.5, gram, 'Mehl'],
    ['1 1/2 g Mehl', 1.5, gram, 'Mehl'],
    ['½ g Mehl', 0.5, gram, 'Mehl'],
    ['1½ g Mehl', 1.5, gram, 'Mehl'],
    ['1 ½ g Mehl', 1.5, gram, 'Mehl'],
    // numbers that are not an amount
    ['500', null, null, '500'],
    ['7up', null, null, '7up'],
    ['7up Zero', null, null, '7up Zero'],
    ['1/0 Mehl', null, null, '1/0 Mehl'],
]

for (const [input, amount, unit, food] of cases) {
    test(`splits "${input}"`, () => {
        assert.deepEqual(splitIngredientInput(input, units), {amount, unit, food})
    })
}

test('matches foods by singular and plural name', () => {
    const onion = {name: 'Zwiebel', pluralName: 'Zwiebeln'}
    assert.equal(foodMatchesText(onion, 'zwieb'), true)
    assert.equal(foodMatchesText(onion, 'Zwiebeln'), true)
    assert.equal(foodMatchesText(onion, ''), true)
    assert.equal(foodMatchesText(onion, 'Mehl'), false)
    assert.equal(foodMatchesText({name: 'Crème fraîche', pluralName: null}, 'creme'), true)
})

const banana = {name: 'Banane', pluralName: 'Bananen'}
const milk = {name: 'Milch', pluralName: null}
const sevenUp = {name: '7 Up', pluralName: null}

const labelCases: [string, {name: string, pluralName: string | null}, string][] = [
    // no amount entered
    ['', banana, 'Banane'],
    ['Bana', banana, 'Banane'],
    ['Bananen', banana, 'Banane'],
    // amount decides between singular and plural, not the entered spelling
    ['2 Bananen', banana, '2 Bananen'],
    ['2 Banane', banana, '2 Bananen'],
    ['1 Bananen', banana, '1 Banane'],
    ['0,5 Banane', banana, '0,5 Bananen'],
    // foods without a plural name
    ['2 Milch', milk, '2 Milch'],
    // units
    ['1 Packung Milch', milk, '1 Packung Milch'],
    ['2 packung Milch', milk, '2 Packungen Milch'],
    ['500 g Bananen', banana, '500 g Bananen'],
    // the number is part of the food name
    ['7 Up', sevenUp, '7 Up'],
    ['2 7 Up', sevenUp, '2 7 Up'],
    // 0 is not a usable amount
    ['0 Bananen', banana, 'Banane'],
]

for (const [input, food, label] of labelCases) {
    test(`labels ${food.name} as "${label}" for "${input}"`, () => {
        assert.equal(foodOptionLabel(food, input, units, n => n.toLocaleString('de')), label)
    })
}

test('resolves amount and unit for the selected food', () => {
    assert.deepEqual(resolveFoodInput(milk, '2 Packungen Milch', units), {amount: 2, unit: pack})
    assert.deepEqual(resolveFoodInput(sevenUp, '7 Up', units), {amount: null, unit: null})
    assert.deepEqual(resolveFoodInput(banana, '0 Bananen', units), {amount: null, unit: null})
})
