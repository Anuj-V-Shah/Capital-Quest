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

async function playDecision(age, choices, fail = false, allowCustomGoal = false) {
    const elements = {};
    const element = id => elements[id] ||= makeElement();
    const videoIds = ['young', 'adult', 'older'].flatMap(stage =>
        ['arms-crossed', 'thoughtful', 'worried'].map(kind => `vid-${stage}-${kind}`));
    element('bitmoji').querySelectorAll = () => videoIds.map(element);
    const state = balance => ({ age, balance, goal: 'singer', goalProgress: 1, income: 12000, investments: 500, netWorth: balance + 500 });
    let startBody;
    let decisionBody;
    const fetch = async (url, options) => {
        if (url.endsWith('/game/start')) startBody = JSON.parse(options.body);
        if (url.endsWith('/game/start')) return { ok: true, json: async () => ({ gameId: 'test', playerState: state(1000) }) };
        if (url.endsWith('/game/advance-year')) return { ok: true, json: async () => ({ playerState: state(1000), nextEvent: { scenario_title: 'Choice', scenario_description: 'Choose', choices, allow_custom_goal: allowCustomGoal } }) };
        if (url.endsWith('/decision/mcq')) { decisionBody = JSON.parse(options.body); return { ok: !fail, json: async () => fail ? { error: 'Failed' } : { playerState: state(900) } }; }
        if (url.endsWith('/game/prepare-next')) return { ok: true };
        throw new Error(`Unexpected request: ${url}`);
    };
    const document = {
        getElementById: element,
        createElement: () => makeElement(),
        addEventListener: (event, handler) => handler(),
    };
    // addEventListener('click', ...) needs a separate name from element.click().
    for (const id of ['start-button', 'next-year-button', 'history-button', 'jump-button', 'exit-button']) {
        const el = element(id);
        el.addEventListener = (event, handler) => { el.clickHandler = handler; };
    }
    let reloaded = false;
    const context = { document, fetch, location: { protocol: 'http:', port: '8000', origin: 'http://localhost:8000' }, window: { location: { reload: () => { reloaded = true; } } }, console: { error() {} }, alert() {} };
    vm.runInNewContext(fs.readFileSync('frontend/script.js', 'utf8'), context);
    await element('start-button').click();
    await element('next-year-button').result;
    return { element, videoIds, wasReloaded: () => reloaded, startBody, getDecisionBody: () => decisionBody };
}

const withdrawal = amount => ({ description: 'Spend', financial_impact: { action: 'WITHDRAWAL', amount } });
const deposit = amount => ({ description: 'Save', financial_impact: { action: 'DEPOSIT', amount } });
const job = { description: 'Work', financial_impact: { income: 12000, title: 'Job' } };

test('the goal screen submits a trimmed custom goal', async () => {
    const { element, getDecisionBody } = await playDecision(18, [deposit(0), deposit(0)], false, true);
    const form = element('choices-container').children[2];
    const input = form.children[1];
    input.value = '  open a bakery  ';
    await form.submit({ preventDefault() {} });
    assert.equal(getDecisionBody().customGoal, 'open a bakery');
    assert.equal(element('split-container').classList.contains('hidden'), true);
});

test('a game starts without a goal and finances are displayed separately', async () => {
    const { element, startBody } = await playDecision(16, [job, job]);
    assert.equal(Object.keys(startBody).length, 0);
    assert.equal(element('income-display').textContent, '$12,000');
    assert.equal(element('net-worth-display').textContent, '$1,500');
});

test('exit returns the player to the welcome screen by reloading', async () => {
    const { element, wasReloaded } = await playDecision(16, [job, job]);
    element('exit-button').click();
    assert.equal(wasReloaded(), true);
});

test('two or three spending options show worried Jimmy on the decision screen for each age', async () => {
    for (const [age, stage] of [[16, 'young'], [24, 'adult'], [50, 'older']]) {
        for (const choices of [[withdrawal(100), withdrawal(50), deposit(0)], [withdrawal(1), withdrawal(2), withdrawal(3)]]) {
            const { element, videoIds } = await playDecision(age, choices);
            assert.equal(element('split-container').classList.contains('hidden'), false);
            assert.equal(element('choices-container').classList.contains('hidden'), false);
            for (const id of videoIds) assert.equal(element(id).classList.contains('hidden'), id !== `vid-${stage}-worried`);
            await element('choices-container').children[0].onclick();
            assert.equal(element('split-container').classList.contains('hidden'), true);
            assert.equal(element('choices-container').classList.contains('hidden'), true);
        }
    }
});

test('fewer than two spending options, zero withdrawals, and job choices use regular videos', async () => {
    for (const choices of [
        [withdrawal(100), deposit(0), deposit(500)],
        [withdrawal(0), withdrawal(5), deposit(0)],
        [withdrawal(5), withdrawal(10)],
        [job, job, job],
    ]) {
        const { element, videoIds } = await playDecision(16, choices);
        assert.equal(element('split-container').classList.contains('hidden'), false);
        for (const id of videoIds.filter(id => id.endsWith('-worried'))) assert.equal(element(id).classList.contains('hidden'), true);
    }
});

test('a failed decision keeps the same decision screen visible', async () => {
    const { element } = await playDecision(16, [withdrawal(10), withdrawal(20), deposit(0)], true);
    await element('choices-container').children[0].onclick();
    assert.equal(element('split-container').classList.contains('hidden'), false);
    assert.equal(element('choices-container').classList.contains('hidden'), false);
    assert.equal(element('vid-young-worried').classList.contains('hidden'), false);
});
