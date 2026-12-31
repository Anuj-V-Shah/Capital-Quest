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
            toggle: (value, force) => force === undefined ? (classes.has(value) ? (classes.delete(value), false) : (classes.add(value), true)) : (force ? (classes.add(value), true) : (classes.delete(value), false)),
        },
        children: [], textContent: '', innerHTML: '', style: {},
        addEventListener(event, handler) { this[event] = handler; },
        appendChild(child) { this.children.push(child); },
        click() { this.result = this.onclick ? this.onclick() : this.clickHandler(); return this.result; },
        play() { return Promise.resolve(); }, pause() {}, focus() {}, setAttribute() {},
    };
}

async function playDecision(age, choices, fail = false, allowCustomGoal = false, pageLocation = { protocol: 'http:', hostname: 'localhost', port: '8000', origin: 'http://localhost:8000' }, rouletteResponse = null, blockWelcomeAutoplay = false, recovery = null) {
    const elements = {};
    const element = id => elements[id] ||= makeElement();
    if (blockWelcomeAutoplay) element('welcome-video').play = () => Promise.reject(new Error('Autoplay blocked'));
    const videoIds = ['young', 'adult', 'older'].flatMap(stage =>
        ['arms-crossed', 'thoughtful', 'worried'].map(kind => `vid-${stage}-${kind}`));
    element('bitmoji').querySelectorAll = () => videoIds.map(element);
    const state = balance => ({ age, balance, goal: 'singer', goalProgress: 1, income: 12000, investments: 500, netWorth: balance + 500 });
    let startBody;
    let startUrl;
    let decisionBody;
    const recoveryTimers = [];
    const prepareBodies = [];
    const fetch = async (url, options) => {
        if (url.endsWith('/game/start')) { startUrl = url; startBody = JSON.parse(options.body); }
        if (url.endsWith('/game/start')) return { ok: true, json: async () => ({ gameId: 'test', playerState: state(1000) }) };
        if (url.endsWith('/game/advance-year')) return { ok: true, json: async () => ({ playerState: state(1000), nextEvent: { scenario_title: 'Choice', scenario_description: 'Choose', choices, allow_custom_goal: allowCustomGoal, ...(recovery ? { ai_fallback: true, notice: 'Both Gemini keys were tried; a prewritten alternative is being used.' } : {}) } }) };
        if (url.endsWith('/decision/mcq')) { decisionBody = JSON.parse(options.body); return { ok: !fail, json: async () => fail ? { error: 'Failed' } : { playerState: state(900), rouletteResult: rouletteResponse } }; }
        if (url.endsWith('/game/prepare-next')) { prepareBodies.push(JSON.parse(options.body)); return { ok: true, json: async () => ({ready: true}) }; }
        if (url.endsWith('/game/ai-recovery')) return { ok: true, json: async () => ({ available: recovery.shift() }) };
        throw new Error(`Unexpected request: ${url}`);
    };
    const document = {
        getElementById: element,
        createElement: () => makeElement(),
        addEventListener: (event, handler) => handler(),
    };
    // addEventListener('click', ...) needs a separate name from element.click().
    for (const id of ['start-button', 'next-year-button', 'history-button', 'exit-button']) {
        const el = element(id);
        el.addEventListener = (event, handler) => { el.clickHandler = handler; };
    }
    let reloaded = false;
    let finishSpin;
    const context = { document, fetch, requestAnimationFrame: callback => callback(), setTimeout: (callback, delay) => { if (delay >= 30000) recoveryTimers.push({callback, delay}); else finishSpin = callback; return 1; }, clearTimeout() {}, location: pageLocation, window: { location: { reload: () => { reloaded = true; } } }, console: { error() {} }, alert() {} };
    vm.runInNewContext(fs.readFileSync('frontend/script.js', 'utf8'), context);
    await element('start-button').click();
    await element('next-year-button').result;
    return { element, videoIds, startUrl, recoveryTimers, prepareBodies, finishSpin: () => finishSpin(), wasReloaded: () => reloaded, startBody, getDecisionBody: () => decisionBody };
}

const withdrawal = amount => ({ description: 'Spend', financial_impact: { action: 'WITHDRAWAL', amount } });
const deposit = amount => ({ description: 'Save', financial_impact: { action: 'DEPOSIT', amount } });
const job = { description: 'Work', financial_impact: { income: 12000, title: 'Job' } };

test('recovery checks back off and preserve the current decision', async () => {
    const {element, recoveryTimers} = await playDecision(25, [deposit(0), deposit(0)], false, false, undefined, null, false, [false, true]);
    const originalChoices = element('choices-container').children.slice();
    assert.equal(recoveryTimers[0].delay, 30000);
    await recoveryTimers[0].callback();
    assert.equal(recoveryTimers[1].delay, 60000);
    await recoveryTimers[1].callback();
    assert.match(element('story-text').textContent, /AI is responding again/);
    assert.deepEqual(element('choices-container').children, originalChoices);
    assert.equal(recoveryTimers.length, 2);
});

test('recovery refreshes an already prepared next year', async () => {
    const {element, recoveryTimers, prepareBodies} = await playDecision(25, [deposit(0), deposit(0)], false, false, undefined, null, false, [true]);
    await element('choices-container').children[0].onclick();
    assert.equal(prepareBodies.length, 1);
    await recoveryTimers[0].callback();
    assert.equal(prepareBodies.length, 2);
    assert.equal(prepareBodies[1].refreshFallback, true);
});

test('blocked welcome autoplay displays an animated fallback without a play button', async () => {
    const { element } = await playDecision(16, [job, job], false, false, undefined, null, true);
    assert.equal(element('welcome-animation').src, 'assets/videos/jimmy-welcome.gif');
    assert.equal(element('welcome-animation').classList.contains('hidden'), false);
    assert.equal(element('welcome-video').classList.contains('hidden'), true);
});

test('game screen no longer includes a jump-to-age control', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    assert.doesNotMatch(html, /jump-age-input|jump-button|Jump to Age/);
});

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


test('local preview ports send game requests to Flask, while hosted pages use their own origin', async () => {
    for (const [pageLocation, expected] of [
        [{ protocol: 'http:', hostname: '127.0.0.1', port: '5500', origin: 'http://127.0.0.1:5500' }, 'http://127.0.0.1:5001'],
        [{ protocol: 'http:', hostname: 'localhost', port: '8000', origin: 'http://localhost:8000' }, 'http://127.0.0.1:5001'],
        [{ protocol: 'https:', hostname: 'example.com', port: '5500', origin: 'https://example.com:5500' }, 'https://example.com:5500'],
        [{ protocol: 'http:', hostname: 'localhost', port: '5001', origin: 'http://localhost:5001' }, 'http://localhost:5001'],
    ]) {
        const { startUrl } = await playDecision(16, [job, job], false, false, pageLocation);
        assert.equal(startUrl, `${expected}/game/start`);
    }
});

test('an empty startup response shows a useful error and restores the welcome screen', async () => {
    const elements = {};
    const element = id => elements[id] ||= makeElement();
    const document = { getElementById: element, addEventListener: (_, handler) => handler() };
    let message;
    const context = { document, location: { protocol: 'http:', hostname: 'localhost', port: '5500', origin: 'http://localhost:5500' },
        fetch: async () => ({ ok: false, status: 404, json: async () => { throw new SyntaxError('Unexpected end of JSON input'); } }),
        console: { error() {} }, alert: text => { message = text; } };
    vm.runInNewContext(fs.readFileSync('frontend/script.js', 'utf8'), context);
    await element('start-button').click();
    assert.match(message, /invalid or empty response.*HTTP 404/);
    assert.equal(element('start-screen').classList.contains('hidden'), false);
    assert.equal(element('game-content').classList.contains('hidden'), true);
    assert.equal(element('loader').classList.contains('hidden'), true);
});


test('custom investment amount is submitted with the selected choice', async () => {
    const investment = { description: 'Invest an amount', effect: 'invest', custom_amount: true, financial_impact: { action: 'WITHDRAWAL', amount: 0 } };
    const { element, getDecisionBody } = await playDecision(21, [investment, deposit(0)]);
    const form = element('choices-container').children[0];
    const input = form.children[1];
    input.value = '750';
    await form.submit({ preventDefault() {} });
    assert.equal(getDecisionBody().amount, 750);
    assert.equal(getDecisionBody().choice.effect, 'invest');
});


test('roulette sends the color, spins to the confirmed result, and continues', async () => {
    const gamble = { description: 'Place bet', effect: 'gamble', custom_amount: true, financial_impact: { action: 'WITHDRAWAL', amount: 0 } };
    const result = { bet: 500, selectedColor: 'red', landedNumber: 15, landedColor: 'black', won: false, profit: -500 };
    const { element, getDecisionBody, finishSpin } = await playDecision(25, [gamble, deposit(0)], false, false, undefined, result);
    element('choices-container').children[0].onclick();
    assert.equal(element('roulette-modal').classList.contains('hidden'), false);
    assert.equal(getDecisionBody(), undefined);
    element('roulette-amount').value = '500';
    element('roulette-selection').value = 'red';
    await element('roulette-form').submit({ preventDefault() {} });
    assert.equal(getDecisionBody().color, 'red');
    assert.equal(getDecisionBody().amount, 500);
    assert.equal(element('roulette-modal').classList.contains('hidden'), false);
    assert.equal(element('roulette-wheel').style.transform, 'rotate(1785deg)');
    assert.equal(element('roulette-continue').disabled, true);
    finishSpin();
    assert.match(element('roulette-result').textContent, /black.*lost.*500/);
    assert.equal(element('roulette-continue').disabled, false);
    element('roulette-continue').click();
    assert.equal(element('roulette-modal').classList.contains('hidden'), true);
});

test('skipping the casino never opens the roulette popup', async () => {
    const gamble = { description: 'Place bet', effect: 'gamble', custom_amount: true, financial_impact: { action: 'WITHDRAWAL', amount: 0 } };
    const { element } = await playDecision(25, [gamble, deposit(0)]);
    await element('choices-container').children[1].onclick();
    assert.equal(element('roulette-modal').classList.contains('hidden'), true);
});


test('roulette popup accepts a number bet and can be cancelled without placing it', async () => {
    const gamble = { description: 'Place bet', effect: 'gamble', custom_amount: true, financial_impact: { action: 'WITHDRAWAL', amount: 0 } };
    const result = { bet: 100, selectedColor: null, selectedNumber: 19, landedNumber: 19, landedColor: 'red', won: true, profit: 3500 };
    const { element, getDecisionBody, finishSpin } = await playDecision(25, [gamble, deposit(0)], false, false, undefined, result);
    const choices = element('choices-container');
    choices.querySelector = () => ({ focus() {} });
    choices.children[0].onclick();
    element('roulette-cancel').click();
    assert.equal(element('roulette-modal').classList.contains('hidden'), true);
    assert.equal(getDecisionBody(), undefined);
    choices.children[0].onclick();
    element('roulette-amount').value = '100';
    element('roulette-selection').value = 'number';
    element('roulette-selection').change();
    assert.equal(element('roulette-number-field').classList.contains('hidden'), false);
    element('roulette-number').value = '19';
    await element('roulette-form').submit({ preventDefault() {} });
    assert.equal(getDecisionBody().number, 19);
    assert.equal(element('roulette-wheel').style.transform, 'rotate(1775deg)');
    finishSpin();
    assert.match(element('roulette-result').textContent, /19 red.*won.*3,500/);
});
