"""The commander: the ONE person who decides the helpers' rules and the training setup (the kit's rules, VISION,
the agents' rules and permissions, the review flow), and who chooses the AUDITOR (default Claude), the AI or person
who reviews the helpers and keeps their rules with the commander. Nobody else, and no AI, may change them through
AIStation. Which model a helper uses is each user's own choice (Team tab).

Setting "commander" (state/config.json) = a profile name; proving it = that profile's PIN (profiles.py: salted
scrypt, checked here, never sent over the LAN; wrong tries wait). Changing who is commander needs the current
commander's PIN and the new one's own PIN.
Limit (said plainly): this guards AIStation's own tools and the AIs. Whoever administers a machine can still edit
its files by hand; the rules files themselves say only the commander may change them.
"""
from . import profiles, roles, team


DEFAULT_AUDITOR = "Claude"
_AUDITOR_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,39}$")


def auditor():
    """Who reviews the helpers' work and keeps their rules (setting "auditor"; the commander chooses; default
    Claude). Named in every rules file the kit writes."""
    a = roles.setting("auditor")
    return a.strip() if isinstance(a, str) and _AUDITOR_RE.match(a.strip()) else DEFAULT_AUDITOR


def set_auditor(who, pin):
    """The commander chooses the auditor (an AI or a person). Needs the commander's PIN."""
    require(pin, "choose the auditor")
    who = (who or "").strip()
    if not _AUDITOR_RE.match(who):
        raise ValueError("an auditor's name is 1-40 letters, digits, spaces or . _ ( ) -")
    roles.set_setting("auditor", who)
    team.log(f"command: {who} is now the auditor (reviews the helpers, keeps their rules)")
    return who


def name():
    """The commander's profile name, or None."""
    n = roles.setting("commander")
    return n.strip() if isinstance(n, str) and n.strip() else None


def is_commander(profile):
    """True if this profile (e.g. the app's active one, already PIN-checked) is the commander."""
    n = name()
    return bool(profile and n and profiles.slug(profile.get("name", "")) == profiles.slug(n))


def _check(who, pin):
    """Raises PermissionError with the reason unless `pin` is `who`'s PIN (and a PIN is set)."""
    pid = profiles.slug(who)
    try:
        p = profiles.get(pid)
    except KeyError:
        raise PermissionError(f"{who}'s profile isn't on this machine (let the profiles sync, or add it)") from None
    if not p.get("pin"):
        raise PermissionError(f"{who}'s profile has no PIN yet: set one first (aistationd.py --profile-pin {who})")
    if not profiles.check_pin(pid, pin):
        raise PermissionError(f"wrong PIN for {who}")


def require(pin, what="change the helpers' rules or training setup"):
    """Raises PermissionError (with the reason) unless `pin` is the commander's PIN."""
    n = name()
    if not n:
        raise PermissionError(f"no commander is set on this machine, so nobody may {what} yet: "
                              f"aistationd.py --commander NAME (a profile with a PIN)")
    try:
        _check(n, pin)
    except PermissionError as e:
        raise PermissionError(f"only the commander ({n}) may {what}: {e}") from None


def _adopt(who, why):
    roles.set_setting("commander", who)
    team.log(f"command: {who} is the commander ({why})")
    return who


def settle(client=None, hub_set=False):
    """Makes sure this machine knows the commander, and says how. The first user is the commander:
    - known here already: nothing changes (a different one on the hub is only reported; PINs decide changes);
    - else the hub's commander, if it has one (a machine joining a home LAN takes the LAN's commander);
    - else, if no hub is set or the hub has none either: the OLDEST profile with a PIN here (a fresh install);
    - a hub that is set but doesn't answer: nothing is decided yet (asked again at the next sync).
    client: a NodeClient for the hub, or None. Returns a short note (or "")."""
    mine, theirs = name(), None
    if client is not None:
        try:
            theirs = client.info().get("commander")
        except Exception:
            return "" if mine else "the hub doesn't answer: the commander is chosen at the next sync"
    elif hub_set and not mine:
        return "the hub doesn't answer: the commander is chosen at the next sync"
    if mine:
        if theirs and profiles.slug(theirs) != profiles.slug(mine):
            return f"note: this machine's commander is {mine}, the hub's is {theirs} (change it with --commander)"
        if client is not None and not theirs:
            try:
                client.put_profiles([], commander=mine)        # a fresh hub learns it
            except Exception:
                pass
        return ""
    if theirs:
        return f"{_adopt(theirs, 'from the hub')} is the commander (from the hub)"
    first = sorted((p for p in profiles.all_profiles() if p.get("pin")), key=lambda p: str(p.get("created", "")))
    if not first:
        return ""
    who = _adopt(first[0]["name"], "the first user with a PIN")
    if client is not None:
        try:
            client.put_profiles([], commander=who)
        except Exception:
            pass
    return f"{who} is the commander: the first user decides the helpers' rules and training setup"


def hub_heard(who):
    """The hub side of settle(): a machine tells a hub that has no commander yet who it is."""
    if not name() and isinstance(who, str) and who.strip():
        _adopt(who.strip(), "told by a machine on the LAN; the hub had none")


def set_commander(new, new_pin, current_pin=None):
    """Makes profile `new` the commander. Needs its own PIN, and the current commander's PIN if one is set."""
    if name():
        require(current_pin, "choose a new commander")
    _check(new.strip(), new_pin)
    p = profiles.get(profiles.slug(new.strip()))
    roles.set_setting("commander", p["name"])
    team.log(f"command: {p['name']} is now the commander (rules + training setup)")
    return p["name"]
