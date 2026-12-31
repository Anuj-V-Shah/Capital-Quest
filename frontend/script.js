// Wait until the HTML is ready before looking up elements or attaching listeners.
document.addEventListener('DOMContentLoaded', () => {
    // Use Flask for local static previews; production and Flask-served pages use their origin.
    const isLocalPreview = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname) &&
        ['8000', '5500'].includes(location.port);
    const API_BASE_URL = (location.protocol === 'file:' || isLocalPreview)
        ? 'http://127.0.0.1:5001'
        : location.origin;
    async function readResponse(response) {
        let data;
        try {
            data = await response.json();
        } catch (error) {
            throw new Error(`The server returned an invalid or empty response (HTTP ${response.status}). Check that the Flask backend is running.`);
        }
        if (!data || typeof data !== 'object' || Array.isArray(data)) {
            throw new Error(`The server returned an invalid response (HTTP ${response.status}).`);
        }
        if (!response.ok || data.error) throw new Error(data.error || `Server error: ${response.status}`);
        return data;
    }

    // Keep the current session and its latest data available to the UI handlers.
    let gameId = null;
    let currentPlayerState = {};
    let preparation = null;
    let recoveryTimer = null;
    let recoveryActive = false;
    let recoveryVersion = 0;
    let recoveryDelay = 30000;
    let advancing = false;

    // Cache page elements that the game updates in response to player actions.
    const loader = document.getElementById('loader');
    const loaderMessage = document.getElementById('loader-message');
    const startScreen = document.getElementById('start-screen');
    const startButton = document.getElementById('start-button');
    const welcomeVideo = document.getElementById('welcome-video');
    const welcomeAnimation = document.getElementById('welcome-animation');
    // iOS Low Power Mode can reject autoplay even for muted inline video.
    // An animated image preserves the welcome animation without requiring a tap.
    welcomeVideo.muted = true;
    const welcomePlayback = welcomeVideo.play();
    if (welcomePlayback && typeof welcomePlayback.catch === 'function') {
        welcomePlayback.catch(() => {
            welcomeAnimation.src = 'assets/videos/jimmy-welcome.gif';
            welcomeAnimation.classList.remove('hidden');
            welcomeVideo.classList.add('hidden');
        });
    }
    const gameContent = document.getElementById('game-content');
    const splitContainer = document.getElementById('split-container');
    const bitmojiContainer = document.getElementById('bitmoji');
    const ageDisplay = document.getElementById('age-display');
    const netWorthDisplay = document.getElementById('net-worth-display');
    const incomeDisplay = document.getElementById('income-display');
    const scenarioTitle = document.getElementById('scenario-title');
    const storyText = document.getElementById('story-text');
    const choicesContainer = document.getElementById('choices-container');
    const nextYearContainer = document.getElementById('next-year-container');
    const nextYearButton = document.getElementById('next-year-button');
    const scorecardModal = document.getElementById('scorecard-modal');
    const rouletteModal = document.getElementById('roulette-modal');
    const rouletteWheel = document.getElementById('roulette-wheel');
    const rouletteResult = document.getElementById('roulette-result');
    const rouletteContinue = document.getElementById('roulette-continue');
    const rouletteForm = document.getElementById('roulette-form');
    const rouletteCash = document.getElementById('roulette-cash');
    const rouletteAmount = document.getElementById('roulette-amount');
    const rouletteSelection = document.getElementById('roulette-selection');
    const rouletteNumberField = document.getElementById('roulette-number-field');
    const rouletteNumber = document.getElementById('roulette-number');
    const rouletteCancel = document.getElementById('roulette-cancel');
    const rouletteSpin = document.getElementById('roulette-spin');
    const rouletteNumbers = [32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10, 5, 24, 16, 33, 1, 20, 14, 31, 9, 22, 18, 29, 7, 28, 12, 35, 3, 26];
    let rouletteChoice = null;
    const historyButton = document.getElementById('history-button');
    const historyDropdown = document.getElementById('history-dropdown');
    const exitButton = document.getElementById('exit-button');

    function stopRecovery() {
        recoveryActive = false;
        recoveryVersion += 1;
        if (recoveryTimer !== null) clearTimeout(recoveryTimer);
        recoveryTimer = null;
        recoveryDelay = 30000;
    }

    function startRecovery() {
        if (recoveryActive) return;
        recoveryActive = true;
        const version = ++recoveryVersion;
        const schedule = () => {
            if (recoveryActive && version === recoveryVersion) recoveryTimer = setTimeout(check, recoveryDelay);
        };
        const check = async () => {
            recoveryTimer = null;
            try {
                const response = await fetch(`${API_BASE_URL}/game/ai-recovery`, {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ gameId })
                });
                const result = await readResponse(response);
                if (!recoveryActive || version !== recoveryVersion) return;
                if (result.available) {
                    stopRecovery();
                    if (storyText.textContent.includes('a prewritten alternative is being used.')) {
                        storyText.textContent += '\n\nAI is responding again. The game will try Gemini for the next AI-generated scenario.';
                    }
                    // Refresh a previously prepared fallback without replacing a choice on screen.
                    if (!advancing && !nextYearContainer.classList.contains('hidden')) {
                        if (preparation) await preparation;
                        if (!advancing && !nextYearContainer.classList.contains('hidden')) preparation = prepareNextYear(true);
                    }
                    return;
                }
            } catch (error) {
                // Retry later without interrupting the player's current decision.
            }
            recoveryDelay = Math.min(recoveryDelay * 2, 300000);
            schedule();
        };
        schedule();
    }

    // Two animations for each stage of the player's life.
    const youngVideos = ['vid-young-arms-crossed', 'vid-young-thoughtful'];
    const adultVideos = ['vid-adult-arms-crossed', 'vid-adult-thoughtful'];
    const olderVideos = ['vid-older-arms-crossed', 'vid-older-thoughtful'];

    // --- VIDEO CONTROL FUNCTIONS ---
    function hideAllVideos() {
        bitmojiContainer.querySelectorAll('video').forEach(vid => {
            vid.pause();
            vid.classList.add('hidden');
        });
    }

    // Hide the other clips before playing the selected character animation.
    function showVideo(videoId) {
        hideAllVideos();
        const video = document.getElementById(videoId);
        if (video) {
            video.currentTime = 0;
            video.classList.remove('hidden');
            video.play().catch(e => console.error("Video play failed:", e));
        }
    }

    //  LOADER
    function showLoader(message = 'Loading...') {
        loaderMessage.textContent = message;
        loader.classList.remove('hidden');
        splitContainer.classList.add('hidden');
    }

    function hideLoader() {
        loader.classList.add('hidden');
    }

    // --- CORE GAME FUNCTIONS ---
    // Reflect the backend’s latest age and finances in the status bar.
    function updateStatusUI(playerState) {
        if (!playerState) return;
        currentPlayerState = playerState;
        if (playerState.age) {
            ageDisplay.textContent = `Age: ${playerState.age}`;
        }
        const formatMoney = value => `${value < 0 ? '-' : ''}$${Math.abs(Math.round(value)).toLocaleString()}`;
        if (typeof playerState.netWorth === 'number') netWorthDisplay.textContent = formatMoney(playerState.netWorth);
        if (typeof playerState.income === 'number') incomeDisplay.textContent = formatMoney(playerState.income);
    }

    // Display an AI-generated scenario and create a button for each choice.
    function renderEvent(event) {
        if (!event || event.error) {
            scenarioTitle.textContent = "An AI Error Occurred";
            storyText.textContent = `Problem generating the next event: ${event?.error || 'Unknown error'}. Try advancing a year.`;
            choicesContainer.innerHTML = '';
            choicesContainer.classList.add('hidden');
            nextYearContainer.classList.remove('hidden');
            splitContainer.classList.add('hidden');
            return;
        }

        if (event.ai_fallback) startRecovery();
        else if (event.ai_generated) stopRecovery();

        // Use the worried animation when at least two of three choices cost money.
        const costlyChoices = event.choices.filter(choice =>
            choice.financial_impact.action === 'WITHDRAWAL' && choice.financial_impact.amount > 0
        ).length;
        let playlist = youngVideos;
        let worriedVideo = 'vid-young-worried';
        if (currentPlayerState.age >= 50) {
            playlist = olderVideos;
            worriedVideo = 'vid-older-worried';
        } else if (currentPlayerState.age >= 24) {
            playlist = adultVideos;
            worriedVideo = 'vid-adult-worried';
        }
        if (event.choices.length === 3 && costlyChoices >= 2) {
            showVideo(worriedVideo);
        } else {
            showVideo(playlist[Math.floor(Math.random() * playlist.length)]);
        }

        scenarioTitle.textContent = event.scenario_title;
        storyText.textContent = event.scenario_description + (event.notice ? `\n\n${event.notice}` : '');
        choicesContainer.innerHTML = '';

        event.choices.forEach(choice => {
            if (choice.custom_amount && choice.effect === 'gamble') {
                const button = document.createElement('button');
                button.textContent = 'Join the casino trip';
                button.onclick = () => openRoulette(choice);
                choicesContainer.appendChild(button);
                return;
            }
            if (choice.custom_amount) {
                const form = document.createElement('form');
                form.className = 'custom-goal-form';
                const label = document.createElement('label');
                const input = document.createElement('input');
                input.id = 'amount-invest';
                label.htmlFor = input.id;
                label.textContent = `Amount to invest (available cash: $${Math.max(0, currentPlayerState.balance).toLocaleString()})`;
                input.type = 'number';
                input.min = '1';
                input.max = String(Math.max(0, Math.floor(currentPlayerState.balance)));
                input.step = '1';
                input.required = true;
                input.placeholder = 'Enter a whole-dollar amount';
                const submit = document.createElement('button');
                submit.type = 'submit';
                submit.textContent = choice.description;
                form.appendChild(label);
                form.appendChild(input);
                form.appendChild(submit);
                form.addEventListener('submit', event => {
                    event.preventDefault();
                    const amount = Number(input.value);
                    if (!Number.isSafeInteger(amount) || amount < 1 || amount > Number(input.max)) {
                        input.focus();
                        return;
                    }
                    return handleChoiceClick(choice, null, amount);
                });
                choicesContainer.appendChild(form);
                return;
            }
            const button = document.createElement('button');
            button.textContent = choice.description;
            button.onclick = () => handleChoiceClick(choice);
            choicesContainer.appendChild(button);
        });

        if (event.allow_custom_goal) {
            const form = document.createElement('form');
            form.className = 'custom-goal-form';
            const label = document.createElement('label');
            label.htmlFor = 'custom-goal';
            label.textContent = 'Or choose your own dream';
            const input = document.createElement('input');
            input.id = 'custom-goal';
            input.type = 'text';
            input.placeholder = 'e.g. open a bakery';
            input.maxLength = 80;
            input.required = true;
            const submit = document.createElement('button');
            submit.type = 'submit';
            submit.textContent = 'Choose my dream';
            form.appendChild(label);
            form.appendChild(input);
            form.appendChild(submit);
            form.addEventListener('submit', event => {
                event.preventDefault();
                const goal = input.value.trim();
                if (!goal) {
                    input.focus();
                    return;
                }
                return handleChoiceClick(null, goal);
            });
            choicesContainer.appendChild(form);
        }

        choicesContainer.classList.remove('hidden');
        nextYearContainer.classList.add('hidden');


        splitContainer.classList.remove('hidden');
    }

    // At retirement, populate the summary and let the player restart.
    function showScorecard(summary) {
        stopRecovery();
        document.getElementById('persona-title').textContent = summary.persona_title;
        document.getElementById('summary-text').textContent = summary.summary;
        document.getElementById('best-decisions').textContent = summary.best_decision;
        document.getElementById('worst-decisions').textContent = summary.worst_decision;
        scorecardModal.classList.remove('hidden');
        document.getElementById('restart-button').focus();
        document.getElementById('restart-button').onclick = () => window.location.reload();
    }

    function openRoulette(choice) {
        rouletteChoice = choice;
        const cash = Math.max(0, Math.floor(currentPlayerState.balance));
        rouletteCash.textContent = `Available cash: $${cash.toLocaleString()}`;
        rouletteAmount.value = '';
        rouletteAmount.max = String(cash);
        rouletteSelection.value = '';
        rouletteNumber.value = '';
        rouletteNumber.required = false;
        rouletteNumberField.classList.add('hidden');
        rouletteForm.classList.remove('hidden');
        rouletteResult.classList.add('hidden');
        rouletteContinue.classList.add('hidden');
        rouletteWheel.style.transition = 'none';
        rouletteWheel.style.transform = 'rotate(0deg)';
        rouletteSpin.disabled = false;
        rouletteCancel.disabled = false;
        rouletteModal.classList.remove('hidden');
        rouletteAmount.focus();
    }
    rouletteSelection.addEventListener('change', () => {
        const isNumber = rouletteSelection.value === 'number';
        rouletteNumberField.classList.toggle('hidden', !isNumber);
        rouletteNumber.required = isNumber;
    });
    rouletteCancel.addEventListener('click', () => {
        rouletteModal.classList.add('hidden');
        rouletteChoice = null;
        choicesContainer.querySelector('button')?.focus();
    });
    rouletteForm.addEventListener('submit', async event => {
        event.preventDefault();
        const amount = Number(rouletteAmount.value);
        if (!Number.isSafeInteger(amount) || amount < 1 || amount > Number(rouletteAmount.max)) {
            rouletteAmount.focus();
            return;
        }
        const choice = rouletteSelection.value;
        const number = Number(rouletteNumber.value);
        if (!['red', 'black', 'number'].includes(choice) ||
            (choice === 'number' && (!Number.isInteger(number) || number < 1 || number > 36))) {
            (choice === 'number' ? rouletteNumber : rouletteSelection).focus();
            return;
        }
        rouletteSpin.disabled = true;
        rouletteCancel.disabled = true;
        const confirmed = await handleChoiceClick(rouletteChoice, null, amount,
            choice === 'number' ? { number } : { color: choice });
        if (!confirmed) {
            rouletteSpin.disabled = false;
            rouletteCancel.disabled = false;
        }
    });

    // Animate the confirmed result, placing the landed number beneath the ball.
    function showRoulette(result) {
        rouletteForm.classList.add('hidden');
        rouletteResult.classList.remove('hidden');
        rouletteContinue.classList.remove('hidden');
        rouletteResult.textContent = 'Spinning…';
        rouletteContinue.disabled = true;
        rouletteWheel.style.transition = 'none';
        rouletteWheel.style.transform = 'rotate(0deg)';
        requestAnimationFrame(() => requestAnimationFrame(() => {
            rouletteWheel.style.transition = '';
            const slot = rouletteNumbers.indexOf(result.landedNumber);
            rouletteWheel.style.transform = `rotate(${1800 - (slot * 10 + 5)}deg)`;
        }));
        const duration = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 50 : 3100;
        setTimeout(() => {
            const change = `${result.profit >= 0 ? '+' : '-'}$${Math.abs(result.profit).toLocaleString()}`;
            const selection = result.selectedColor || `number ${result.selectedNumber}`;
            rouletteResult.textContent = `Landed on ${result.landedNumber} ${result.landedColor}. You bet on ${selection} and ${result.won ? 'won' : 'lost'} ${change}.`;
            rouletteContinue.disabled = false;
            rouletteContinue.focus();
        }, duration);
    }
    rouletteContinue.addEventListener('click', () => {
        rouletteModal.classList.add('hidden');
        rouletteChoice = null;
        nextYearButton.focus();
    });

    // EVENT LISTENERS AND HANDLERS
    // Return to the welcome screen and discard the current browser session.
    exitButton.addEventListener('click', () => window.location.reload());

    // Prepare the next scenario in the background after the current choice is saved.
    async function prepareNextYear(refreshFallback = false) {
        try {
            const response = await fetch(`${API_BASE_URL}/game/prepare-next`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ gameId, ...(refreshFallback ? { refreshFallback: true } : {}) })
            });
            await readResponse(response);
        } catch (error) {
            console.error('Could not prepare the next year:', error);
        }
    }

    // Send the selected choice to the financial-decision or job endpoint.
    async function handleChoiceClick(choice, customGoal = null, amount = null, betSelection = null) {
        showLoader();
        const endpoint = customGoal !== null || choice.financial_impact.hasOwnProperty('action') ? '/decision/mcq' : '/decision/job';

        try {
            const response = await fetch(`${API_BASE_URL}${endpoint}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(customGoal !== null ? { gameId, customGoal } : amount !== null ? { gameId, choice, amount, ...(betSelection || {}) } : { gameId, choice })
            });
            const data = await readResponse(response);
            scenarioTitle.textContent = "Decision Made";
            storyText.textContent = `You decided: ${customGoal !== null ? customGoal : amount !== null ? `${choice.effect === 'invest' ? 'Invest' : 'Gamble'} $${amount.toLocaleString()}` : choice.description}`;
            if (data.playerState) {
                updateStatusUI(data.playerState);
            }
            choicesContainer.classList.add('hidden');
            nextYearButton.textContent = data.nextDecision === 'college' ? 'Continue to College Decision' : 'Advance to Next Year';
            nextYearContainer.classList.remove('hidden');
            splitContainer.classList.add('hidden');
            if (data.rouletteResult) {
                const result = data.rouletteResult;
                storyText.textContent = `Roulette landed on ${result.landedNumber} ${result.landedColor}. You ${result.won ? 'won' : 'lost'} $${Math.abs(result.profit).toLocaleString()}.`;
                showRoulette(result);
            }
            preparation = prepareNextYear();
            return true;
        } catch (error) {
            console.error("handleChoiceClick Error:", error);
            alert(`Could not confirm the decision: ${error.message}. Check the game state before trying again.`);
            splitContainer.classList.remove('hidden');
            return false;
        } finally {
            hideLoader();
        }
    }

    // Advance the simulation and show the next event or the final scorecard.
    nextYearButton.addEventListener('click', async () => {
        advancing = true;
        showLoader('Loading your next year...');
        nextYearButton.disabled = true;
        try {
            // If the player clicks early, wait for the existing request instead of starting another.
            if (preparation) await preparation;
            preparation = null;
            const response = await fetch(`${API_BASE_URL}/game/advance-year`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ gameId })
            });
            const data = await readResponse(response);
            if (data.gameOver) {
                showScorecard(data.finalSummary);
                splitContainer.classList.add('hidden');
            } else {
                updateStatusUI(data.playerState);
                renderEvent(data.nextEvent);
            }
        } catch (error) {
            console.error("advance-year Error:", error);
            scenarioTitle.textContent = "Error Advancing Year";
            storyText.textContent = `Could not advance: ${error.message} If the connection was interrupted, check the game state before retrying.`;
            splitContainer.classList.add('hidden');
            nextYearContainer.classList.remove('hidden');
        } finally {
            advancing = false;
            nextYearButton.disabled = false;
            hideLoader();
        }
    });

    // Load transactions on demand when the player opens the history dropdown.
    historyButton.addEventListener('click', async () => {
        const isVisible = historyDropdown.classList.toggle('show');
        historyButton.setAttribute('aria-expanded', String(isVisible));
        if (!isVisible) return;
        historyDropdown.innerHTML = '<li>Loading...</li>';
        try {
            const response = await fetch(`${API_BASE_URL}/game/history`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ gameId })
            });
            const data = await readResponse(response);
            const transactionLog = data.transaction_history || [];
            historyDropdown.innerHTML = '';
            if (transactionLog.length > 0) {
                transactionLog.forEach(item => {
                    const li = document.createElement('li');
                    const amountText = item.type === 'deposit' ? `(+\$${Math.round(item.amount).toLocaleString()})` : `(-\$${Math.round(item.amount).toLocaleString()})`;
                    li.textContent = `${item.transaction_date}: ${item.description || item.type} ${amountText}`;
                    historyDropdown.appendChild(li);
                });
            } else {
                historyDropdown.innerHTML = '<li>No transactions yet.</li>';
            }
        } catch (error) {
            console.error("Failed to load history:", error);
            historyDropdown.innerHTML = '<li>Error loading history</li>';
        }
    });

    // Start Jimmy's game session, then request his first event.
    startButton.addEventListener('click', async () => {
        showLoader();
        startScreen.classList.add('hidden');
        gameContent.classList.remove('hidden');
        try {
            const response = await fetch(`${API_BASE_URL}/game/start`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({})
            });
            const data = await readResponse(response);
            gameId = data.gameId;
            updateStatusUI(data.playerState);
            nextYearButton.click();
        } catch (error) {
            hideLoader();
            console.error("Failed to start game:", error);
            const message = error instanceof TypeError
                ? `Cannot connect to the game server at ${API_BASE_URL}. Start Flask with python -m backend.app and try again.`
                : error.message;
            alert(`Could not start the game: ${message}`);
            gameContent.classList.add('hidden');
            startScreen.classList.remove('hidden');
            startButton.focus();
        }
    });
});
