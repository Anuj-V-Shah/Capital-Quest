// Run with: node --test test/test_frontend_videos.js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function makeElement() {
    const classes = new Set(['hidden']);
    return {
        classList: {
            add: value => classes.add(value),
            remove: value => classes.delete(value),
            contains: value => classes.has(value),
            toggle: value => classes.has(value) ? (classes.delete(value), false) : (classes.add(value), true),
        },
        children: [], textContent: '', innerHTML: '',
        addEventListener(event, handler) { this[event] = handler; },
        appendChild(child) { this.children.push(child); },
        click() { this.result = this.onclick ? this.onclick() : this.clickHandler(); return this.result; },
        play() { return Promise.resolve(); }, pause() {}, focus() {}, setAttribute() {},
    };
}

async function playDecision(age, balanceAfter, fail = false) {
    const elements = {};
    const element = id => elements[id] ||= makeElement();
    const videoIds = ['young', 'adult', 'older'].flatMap(stage =>
        ['arms-crossed', 'thoughtful', 'worried'].map(kind => `vid-${stage}-${kind}`));
    element('bitmoji').querySelectorAll = () => videoIds.map(element);
    const choice = { description: 'Make a choice', financial_impact: { action: 'WITHDRAWAL', amount: 100 } };
    const state = balance => ({ age, balance });
    const fetch = async url => {
        if (url.endsWith('/game/start')) return { ok: true, json: async () => ({ gameId: 'test', playerState: state(1000) }) };
        if (url.endsWith('/game/advance-year')) return { ok: true, json: async () => ({ playerState: state(1000), nextEvent: { scenario_title: 'Choice', scenario_description: 'Choose', choices: [choice] } }) };
        if (url.endsWith('/decision/mcq')) return { ok: !fail, json: async () => fail ? { error: 'Failed' } : { playerState: state(balanceAfter) } };
        if (url.endsWith('/game/prepare-next')) return { ok: true };
        throw new Error(`Unexpected request: ${url}`);
    };
    const document = {
        getElementById: element,
        createElement: () => makeElement(),
        addEventListener: (event, handler) => handler(),
    };
    // addEventListener('click', ...) needs a separate name from element.click().
    for (const id of ['start-button', 'next-year-button', 'history-button', 'jump-button']) {
        const el = element(id);
        el.addEventListener = (event, handler) => { el.clickHandler = handler; };
    }
    const context = { document, fetch, location: { protocol: 'http:', port: '8000', origin: 'http://localhost:8000' }, console: { error() {} }, alert() {} };
    vm.runInNewContext(fs.readFileSync('frontend/script.js', 'utf8'), context);
    await element('start-button').click();
    await element('next-year-button').result;
    await element('choices-container').children[0].onclick();
    return { element, videoIds };
}

test('a confirmed loss shows the worried video for each age group', async () => {
    for (const [age, stage] of [[16, 'young'], [24, 'adult'], [50, 'older']]) {
        const { element, videoIds } = await playDecision(age, 900);
        assert.equal(element('split-container').classList.contains('hidden'), false);
        assert.equal(element('choices-container').classList.contains('hidden'), true);
        for (const id of videoIds) assert.equal(element(id).classList.contains('hidden'), id !== `vid-${stage}-worried`);
    }
});

test('a decision with no loss does not show a worried video', async () => {
    for (const balance of [1000, 1100]) {
        const { element, videoIds } = await playDecision(16, balance);
        assert.equal(element('split-container').classList.contains('hidden'), true);
        for (const id of videoIds.filter(id => id.endsWith('-worried'))) assert.equal(element(id).classList.contains('hidden'), true);
    }
});

test('a failed decision does not show worried Jimmy', async () => {
    const { element, videoIds } = await playDecision(16, 900, true);
    assert.equal(element('choices-container').classList.contains('hidden'), false);
    for (const id of videoIds.filter(id => id.endsWith('-worried'))) assert.equal(element(id).classList.contains('hidden'), true);
});
