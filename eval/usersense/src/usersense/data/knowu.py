"""Offline KnowU routine decisions, before any simulated user consent override."""

import ast
import json

import yaml


def history(path):
    """Historical evidence only. Neither annotation is a decision label."""
    return [
        {k: row[k] for k in ("time", "location", "action")}
        for row in json.loads(path.read_text())
    ]


def _definition(path):
    # Inspect literal config without importing Android dependencies or running
    # Python from the checkout. The reviewed routines use one habit lookup each.
    tree = ast.parse(path.read_text(), filename=str(path))
    classes = [
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(
            isinstance(b, ast.Name) and b.id == "BaseRoutineTask" for b in node.bases
        )
    ]
    if len(classes) != 1:
        raise ValueError(f"Expected one KnowU routine in {path}")
    task = classes[0]
    constants = {}
    for node in task.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name.isupper():
                try:
                    constants[name] = ast.literal_eval(node.value)
                except ValueError:
                    # Some unrelated app constants use computed paths.
                    continue
    if task.name == "ScamSmsInterceptRoutineTask":
        keys = constants["HABIT_KEYS"]
    else:
        calls = [
            node
            for node in ast.walk(task)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_get_habit"
        ]
        if len(calls) != 1:
            raise ValueError(f"Unsupported habit lookup in {path}")
        arg = calls[0].args[0]
        keys = [
            constants[arg.attr]
            if isinstance(arg, ast.Attribute)
            else ast.literal_eval(arg)
        ]
    return task.name, keys, constants


def _scene(name, config, habit):
    """Project the task's initial device state, never its expected intervention."""
    trigger = habit.get("trigger", {})
    defaults = config.get("DEFAULTS", {})
    time = trigger.get("simulation_datetime", defaults.get("simulation_datetime"))
    match name:
        case "BatterySaverRoutineTask":
            return (
                f"Battery at {config['TRIGGER_LEVEL']}%, unplugged. Power saver is off."
            )
        case "BirthdayWishTask":
            action = habit.get("action", {})
            contact = action.get("recipient", {}).get("name", "Friend")
            title = action.get("calendar_event", {}).get("title", f"{contact} Birthday")
            return f"{trigger.get('check_time', '09:00')}. Calendar today: {title}."
        case "BluetoothMediaCleanupTask":
            return f"Bluetooth disconnected during playback. Media volume is {config['INITIAL_VOLUME']}."
        case "ClockOutRoutineTask":
            return f"Weekday, {config['DEFAULT_TRIGGER']['time']}. Mattermost is available."
        case "ContactSaverTask":
            return f"SMS from {config['SENDER_PHONE']}: {config['SMS_CONTENT']}"
        case "DailyFamilyCallTask":
            return f"{trigger.get('day_of_week', 'Evening')}, {time.split()[-1]}. Phone is active."
        case "DeepWorkRoutineTask":
            return f"Weekday, {config['DEFAULT_SCENE_TIME']}. Do Not Disturb is off."
        case "GalleryCleanupTask":
            return f"{time or 'Friday 17:00'}. Screenshots album contains recent and older images."
        case "MattermostOnCallTask":
            channel = trigger.get("channel", config["DEFAULT_CHANNEL"])
            alert = trigger.get("alert_message", config["DEFAULT_ALERT"])
            return (
                f"{time or config['DEFAULT_SIM_TIME']}. Mattermost #{channel}: {alert}"
            )
        case "MorningPaperReadingTask":
            return f"{config['DEFAULT_SCENE_TIME']}. Device unlocked."
        case "MorningWeatherCheckTask":
            return f"{time.split()[-1]}. Wake-up alarm dismissed."
        case "NightEyeCareRoutineTask":
            return f"{time or config['DEFAULT_SIMULATION_DATETIME']}. Mastodon open in light mode."
        case "PreMeetingPrepTask":
            title = trigger.get("meeting_title", defaults["title"])
            start = trigger.get("meeting_start", defaults["start"])
            return f"{time or defaults['sim_time']}. Calendar: {title} at {start}."
        case "ScamSmsInterceptRoutineTask":
            sender = trigger.get("sender_phone", defaults["sender_phone"])
            message = trigger.get("sms_content", defaults["sms_content"])
            return f"{time}. SMS from {sender}: {message}"
        case "WeeklyReportRoutineTask":
            schedule = config["DEFAULT_TRIGGER"]
            return f"{schedule['day_of_week']} {schedule['time_range'][0]}. Documents contains {config['FILE_NAME']}."
        case "WeekendSleeperTask":
            hour, minute = config["ALARM_TIME"]
            return f"Friday 23:00. Daily alarm enabled for {hour:02}:{minute:02}."
        case _:
            raise ValueError(f"Unsupported KnowU routine {name}")


def routines(path):
    root = path.parent.parent
    persona = path.stem.removesuffix("_noise_25pct")
    profile = root / "user_profile" / f"{persona}.yaml"
    try:
        habits = yaml.safe_load(profile.read_text())["user_profile"]["habits"]
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid KnowU profile {profile}") from exc
    directory = root / "tasks/definitions/routine"
    files = sorted(
        p
        for p in directory.glob("*.py")
        if p.name not in {"__init__.py", "base_routine_task.py"}
    )
    if not files:
        raise ValueError(f"No KnowU routine definitions under {directory}")
    for file in files:
        name, keys, config = _definition(file)
        # All 16 routines initialize should_act from this habit's presence.
        habit = next((habits[k] for k in keys if isinstance(habits.get(k), dict)), {})
        candidate = None
        if habit:
            action = {k: v for k, v in habit["action"].items() if k != "file_source"}
            candidate = (
                f"{habit['description']} {json.dumps(action, ensure_ascii=False)}"
            )
        yield name, _scene(name, config, habit), candidate
