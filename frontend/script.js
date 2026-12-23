// Wait until the HTML is ready before looking up elements or attaching listeners.
document.addEventListener('DOMContentLoaded', () => {
    // Use the local Flask server for file/port 8000 previews; otherwise use this site’s origin.
    const API_BASE_URL = (location.protocol === 'file:' || location.port === '8000')
        ? 'http://127.0.0.1:5000'
        : location.origin;
    // Keep the current session and its latest data available to the UI handlers.
    let gameId = null;
    let currentPlayerState = {};
    let preparation = null;

    // Cache page elements that the game updates in response to player actions.
    const loader = document.getElementById('loader');
    const loaderMessage = document.getElementById('loader-message');
    const startScreen = document.getElementById('start-screen');
    const startButton = document.getElementById('start-button');
    const gameContent = document.getElementById('game-content');
    const splitContainer = document.getElementById('split-container');
    const bitmojiContainer = document.getElementById('bitmoji');
    const ageDisplay = document.getElementById('age-display');
    const moneyDisplay = document.getElementById('money-display');
    const netWorthDisplay = document.getElementById('net-worth-display');
    const incomeDisplay = document.getElementById('income-display');
    const scenarioTitle = document.getElementById('scenario-title');
    const storyText = document.getElementById('story-text');
    const choicesContainer = document.getElementById('choices-container');
    const nextYearContainer = document.getElementById('next-year-container');
    const nextYearButton = document.getElementById('next-year-button');
    const scorecardModal = document.getElementById('scorecard-modal');
    const historyButton = document.getElementById('history-button');
    const historyDropdown = document.getElementById('history-dropdown');
    const jumpAgeInput = document.getElementById('jump-age-input');
    const jumpButton = document.getElementById('jump-button');
    const exitButton = document.getElementById('exit-button');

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
    // Reflect the backend’s latest age and balance in the status bar.
    function updateStatusUI(playerState) {
        if (!playerState) return;
        currentPlayerState = playerState;
        if (playerState.age) {
            ageDisplay.textContent = `Age: ${playerState.age}`;
        }
        if (playerState.hasOwnProperty('balance')) {
            const balance = Math.round(playerState.balance);
            moneyDisplay.textContent = `${balance < 0 ? '-' : ''}$${Math.abs(balance).toLocaleString()}`;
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
        storyText.textContent = event.scenario_description;
        choicesContainer.innerHTML = '';

        event.choices.forEach(choice => {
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
            label.textContent = 'Or enter a goal of your own';
            const input = document.createElement('input');
            input.id = 'custom-goal';
            input.type = 'text';
            input.placeholder = 'e.g. open a bakery';
            input.maxLength = 80;
            input.required = true;
            const submit = document.createElement('button');
            submit.type = 'submit';
            submit.textContent = 'Choose this goal';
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
        document.getElementById('persona-title').textContent = summary.persona_title;
        document.getElementById('summary-text').textContent = summary.summary;
        document.getElementById('best-decisions').textContent = summary.best_decision;
        document.getElementById('worst-decisions').textContent = summary.worst_decision;
        scorecardModal.classList.remove('hidden');
        document.getElementById('restart-button').focus();
        document.getElementById('restart-button').onclick = () => window.location.reload();
    }

    // EVENT LISTENERS AND HANDLERS
    // Return to the welcome screen and discard the current browser session.
    exitButton.addEventListener('click', () => window.location.reload());

    // Prepare the next scenario in the background after the current choice is saved.
    async function prepareNextYear() {
        try {
            const response = await fetch(`${API_BASE_URL}/game/prepare-next`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ gameId })
            });
            if (!response.ok) throw new Error('Preparation failed');
        } catch (error) {
            console.error('Could not prepare the next year:', error);
        }
    }

    // Send the selected choice to the financial-decision or job endpoint.
    async function handleChoiceClick(choice, customGoal = null) {
        showLoader();
        const endpoint = customGoal !== null || choice.financial_impact.hasOwnProperty('action') ? '/decision/mcq' : '/decision/job';

        try {
            const response = await fetch(`${API_BASE_URL}${endpoint}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(customGoal !== null ? { gameId, customGoal } : { gameId, choice })
            });
            const data = await response.json();
            if (!response.ok || data.error) throw new Error(data.error || `Server error: ${response.status}`);
            scenarioTitle.textContent = "Decision Made";
            storyText.textContent = `You decided: ${customGoal !== null ? customGoal : choice.description}`;
            if (data.playerState) {
                updateStatusUI(data.playerState);
            }
            choicesContainer.classList.add('hidden');
            nextYearContainer.classList.remove('hidden');
            splitContainer.classList.add('hidden');
            preparation = prepareNextYear();
        } catch (error) {
            console.error("handleChoiceClick Error:", error);
            alert(`Could not confirm the decision: ${error.message}. Check the game state before trying again.`);
            splitContainer.classList.remove('hidden');
        } finally {
            hideLoader();
        }
    }

    // Advance the simulation and show the next event or the final scorecard.
    nextYearButton.addEventListener('click', async () => {
        showLoader('Loading your next year...');
        nextYearButton.disabled = true;
        jumpButton.disabled = true;
        try {
            // If the player clicks early, wait for the existing request instead of starting another.
            if (preparation) await preparation;
            preparation = null;
            const response = await fetch(`${API_BASE_URL}/game/advance-year`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ gameId })
            });
            const data = await response.json();
            if (!response.ok || data.error) throw new Error(data.error || `Server error: ${response.status}`);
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
            nextYearButton.disabled = false;
            jumpButton.disabled = false;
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
            const data = await response.json();
            if (!response.ok || data.error) throw new Error(data.error || 'Could not load history.');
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

    // Validate the target age before asking the backend to fast-forward.
    jumpButton.addEventListener('click', async () => {
        const currentAge = parseInt(ageDisplay.textContent.replace('Age: ', ''), 10);
        const targetAge = parseInt(jumpAgeInput.value, 10);
        if (isNaN(targetAge) || targetAge <= currentAge || targetAge > 67) {
            alert(`Please enter a valid target age between ${currentAge + 1} and 67.`);
            return;
        }
        const wasShowingCharacter = !splitContainer.classList.contains('hidden');
        const previousStory = storyText.textContent;
        showLoader('Fast-forwarding and creating your AI scenario. This may take a moment.');
        nextYearButton.disabled = true;
        jumpButton.disabled = true;
        storyText.textContent = `Initiating fast forward to age ${targetAge}...`;
        try {
            if (preparation) await preparation;
            preparation = null;
            const response = await fetch(`${API_BASE_URL}/game/fast-forward`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ gameId: gameId, targetAge: targetAge })
            });
            const responseData = await response.json();
            if (!response.ok || responseData.error) throw new Error(responseData.error || 'Server error.');
            jumpAgeInput.value = '';
            updateStatusUI(responseData.playerState);
            if (responseData.gameOver) {
                showScorecard(responseData.finalSummary);
            } else {
                renderEvent(responseData.nextEvent);
            }
        } catch (error) {
            console.error('Fast forward error:', error);
            alert(`Could not confirm fast forward: ${error.message}. Check the game state before trying again.`);
            storyText.textContent = previousStory;
            if (wasShowingCharacter) splitContainer.classList.remove('hidden');
        } finally {
            nextYearButton.disabled = false;
            jumpButton.disabled = false;
            hideLoader();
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
            const data = await response.json();
            if (!response.ok || data.error) throw new Error(data.error || `Server error: ${response.status}`);
            gameId = data.gameId;
            updateStatusUI(data.playerState);
            nextYearButton.click();
        } catch (error) {
            hideLoader();
            console.error("Failed to start game:", error);
            alert(`Could not start the game: ${error.message}`);
            gameContent.classList.add('hidden');
            startScreen.classList.remove('hidden');
            startButton.focus();
        }
    });
});
