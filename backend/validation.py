"""Validation of model-generated game content."""

def valid_scenario(scenario):
    if not isinstance(scenario, dict) or not isinstance(scenario.get('scenario_title'), str) or not isinstance(scenario.get('scenario_description'), str):
        return False
    choices = scenario.get('choices')
    if not isinstance(choices, list):
        return False
    if not choices:
        return scenario.get('allow_custom_goal') is True
    for choice in choices:
        if not isinstance(choice, dict) or not isinstance(choice.get('description'), str):
            return False
        impact = choice.get('financial_impact')
        if not isinstance(impact, dict):
            return False
        if 'action' in impact:
            if impact['action'] not in ('DEPOSIT', 'WITHDRAWAL') or type(impact.get('amount')) is not int or impact['amount'] < 0 or not isinstance(impact.get('description'), str):
                return False
        elif type(impact.get('income')) is not int or not 0 <= impact['income'] <= 500000 or not isinstance(impact.get('title'), str):
            return False
    # A scenario should contain one kind of choice, not a mixture of jobs and transactions.
    return all(('action' in c['financial_impact']) == ('action' in choices[0]['financial_impact']) for c in choices)


def goal_scenario_errors(event):
    """Return fixed diagnostic codes only; never include generated or player data."""
    if not isinstance(event, dict):
        return ['not_an_object']
    errors = []
    for field in ('scenario_title', 'scenario_description'):
        if not isinstance(event.get(field), str) or not event[field].strip():
            errors.append('invalid_' + field)
    choices = event.get('choices')
    if not isinstance(choices, list) or len(choices) != 3:
        errors.append('invalid_choice_count')
        return errors
    for choice in choices:
        if not isinstance(choice, dict):
            errors.append('invalid_choice')
            continue
        if not isinstance(choice.get('description'), str) or not choice['description'].strip():
            errors.append('invalid_choice_description')
        impact = choice.get('financial_impact')
        if not isinstance(impact, dict):
            errors.append('invalid_financial_impact')
        else:
            if impact.get('action') not in ('DEPOSIT', 'WITHDRAWAL'):
                errors.append('invalid_action')
            if type(impact.get('amount')) is not int or impact['amount'] < 0:
                errors.append('invalid_amount')
            if not isinstance(impact.get('description'), str) or not impact['description'].strip():
                errors.append('invalid_impact_description')
        if type(choice.get('advances_goal')) is not bool:
            errors.append('invalid_advances_goal')
    if not any(isinstance(c, dict) and c.get('advances_goal') is True for c in choices):
        errors.append('no_goal_progress_choice')
    return list(dict.fromkeys(errors))


def valid_goals(value):
    if not isinstance(value, dict):
        return False
    goals = value.get('goals')
    return (isinstance(goals, list) and len(goals) == 2 and
            all(isinstance(goal, str) and goal.strip() and len(goal.strip()) <= 60 and
                '\n' not in goal and '\r' not in goal for goal in goals) and
            len({goal.strip().casefold() for goal in goals}) == 2)


def valid_regular(value, job):
    return (valid_scenario(value) and bool(value['choices']) and all(
        ('income' in item['financial_impact'] and 'action' not in item['financial_impact']) if job
        else ('action' in item['financial_impact'] and 'income' not in item['financial_impact'])
        for item in value['choices']))


def valid_summary(value):
    return isinstance(value, dict) and all(
        isinstance(value.get(key), str) and value[key].strip()
        for key in ('persona_title', 'summary', 'best_decision', 'worst_decision'))


