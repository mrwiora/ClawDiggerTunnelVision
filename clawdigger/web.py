"""Pages that show reviews, queue, repositories, consumption and limits. ``site.py`` serves them.

The web page runs in a process of its own that has no keys and no write access to the
database, only the secret with which people sign in through GitHub. It can only
activate or pause a repository, order a review of all of it and start a waiting review,
which the service then carries out, and create access tokens for the API. Titles and findings contain text of strangers, so
everything goes through ``_e`` and the page allows no scripts but the files web.js and copy.js, and no inline styles.
What needs a person is found in ``needs.py``, and the drawings stand in ``marks.py``.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from functools import cached_property
from html import escape
from importlib.metadata import version
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit

from clawdigger import limits, marks, needs, project, signin, starter
from clawdigger.access import DAYS as TOKEN_DAYS
from clawdigger.access import (
    MAX_BUDGET,
    MAX_DAYS,
    MAX_NAME,
    NONE,
    READ,
    WRITE,
    Creator,
    Rights,
    Token,
    Tokens,
    is_valid,
    spent_this_month,
)
from clawdigger.control import Control, Repositories
from clawdigger.limits import DAYS
from clawdigger.needs import Need
from clawdigger.openssf import NAMES, NOTES, STATES, first_files
from clawdigger.provider import BATCH_SHARE
from clawdigger.publish import confidential
from clawdigger.review import BLOCKING
from clawdigger.settings import (
    REPO_FILE,
    Settings,
    Unknown,
    approval_unclear,
    principle,
    principle_page,
)
from clawdigger.signin import SignIn, SignInError
from clawdigger.store import (
    CONFLICT,
    IN_BATCH,
    LIMIT,
    WEB_PAGE,
    Job,
    Store,
    can_start_now,
    plain,
    waits_for_attempt,
)
from clawdigger.texts import Texts

log = logging.getLogger("clawdigger")

COLOURS = 3  # models with a colour of their own in the diagram of the cost per repository
PORT = 8080
PAGE = 30  # jobs on one page
#: Logo of GitHub, from its Octicons (MIT license, Copyright GitHub Inc.).
_GITHUB_LOGO = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'
    "M10.226 17.284c-2.965-.36-5.054-2.493-5.054-5.256 0-1.123.404-2.336 1.078-3.144-.292-.741-.247-2.314"
    ".09-2.965.898-.112 2.111.36 2.83 1.01.853-.269 1.752-.404 2.853-.404 1.1 0 1.999.135 2.807.382.696-."
    "629 1.932-1.1 2.83-.988.315.606.36 2.179.067 2.942.72.854 1.101 2 1.101 3.167 0 2.763-2.089 4.852-5."
    "098 5.234.763.494 1.28 1.572 1.28 2.807v2.336c0 .674.561 1.056 1.235.786 4.066-1.55 7.255-5.615 7.25"
    "5-10.646C23.5 6.188 18.334 1 11.978 1 5.62 1 .5 6.188.5 12.545c0 4.986 3.167 9.12 7.435 10.669.606.2"
    "25 1.19-.18 1.19-.786V20.63a2.9 2.9 0 0 1-1.078.224c-1.483 0-2.359-.808-2.987-2.313-.247-.607-.517-."
    "966-1.034-1.033-.27-.023-.359-.135-.359-.27 0-.27.45-.471.898-.471.652 0 1.213.404 1.797 1.235.45.65"
    "1.921.943 1.483.943.561 0 .92-.202 1.437-.719.382-.381.674-.718.944-.943"
    '"/></svg>')
_TABS = {"/": "Overview", "/repositories": "Repositories", "/consumption": "Cost"}
TOKENS = "/tokens"
THEME = "/theme"
THEMES = ("auto", "light", "dark")  # the first one follows the system
FIRST = 8  # entries of the list of what needs a person that are always open
SOME = 5  # unknown settings that are named there
CLEAN_CODE = "clean_code"
_KINDS = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", CLEAN_CODE: "Clean code"}
_COUNTS = ("Nothing needs a person.", "One thing needs a person.", "Two things need a person.", "Three things need a person.",
           "Four things need a person.")
_OWN_UNKNOWN = ("The service does not know these entries in clawdigger.yml and leaves them out. Either they are misspelt, or they "
                "need a newer version of the service. A restriction that is misspelt does not hold.")
_UNKNOWN = ("The service does not know these entries in the settings of the repository and leaves them out. Either they are "
            "misspelt, or they need a newer version of the service.")
_LEVELS = {NONE: "No access", READ: "Read", WRITE: "Read and write"}
_GERMAN = {
    "Overview": "Übersicht", "Limits": "Limits", "Queue": "Warteschlange",
    "Reviews": "Reviews", "Nothing is waiting.": "Nichts wartet.", "No reviews yet.": "Noch keine Reviews.",
    "5 hours": "5 Stunden", "week": "Woche", "month": "Monat", "{} of {}": "{} von {}", "resets {}": "neu ab {}",
    "(in {})": "(in {})", "{} day": "{} Tag", "{} days": "{} Tagen",
    "not begun": "noch nicht begonnen", "Pull request": "Pull Request", "State": "Zustand", "Result": "Ergebnis",
    "Lines": "Zeilen", "Cost": "Kosten", "Date": "Datum", "from {}": "ab {}",
    "The service has not asked GitHub yet.": "Der Dienst hat GitHub noch nicht gefragt.",
    "The service does not answer.": "Der Dienst meldet sich nicht.", "Reviews are running.": "Reviews laufen.",
    "Reviews are waiting.": "Reviews warten.", "Nothing is running.": "Nichts läuft.",
    "Nothing needs a person.": "Nichts braucht einen Menschen.", "One thing needs a person.": "Eine Sache braucht einen Menschen.",
    "Two things need a person.": "Zwei Dinge brauchen einen Menschen.",
    "Three things need a person.": "Drei Dinge brauchen einen Menschen.",
    "Four things need a person.": "Vier Dinge brauchen einen Menschen.", "{} things need a person.": "{} Dinge brauchen einen Menschen.",
    "It was last active at {}. What stands here may be out of date.":
        "Er war zuletzt aktiv: {}. Was hier steht, kann veraltet sein.",
    "The service last asked GitHub at {}. This page updates itself.":
        "Der Dienst hat GitHub zuletzt um {} gefragt. Diese Seite aktualisiert sich selbst.",
    "Nothing new is reviewed there.": "Dort wird nichts Neues geprüft.",
    "Needs a person": "Braucht einen Menschen", "Nothing.": "Nichts.", "{} more": "{} weitere",
    "ClawDigger does not know here whether somebody has merged or closed a pull request since its last review. After {} days, "
    "it is not listed any more.":
        "ClawDigger weiß hier nicht, ob ein Pull Request seit seinem letzten Review gemergt oder geschlossen wurde. Nach {} Tagen "
        "steht er nicht mehr in der Liste.",
    "{} of {} findings are still open": "{} von {} Befunden sind noch offen",
    "{} has blocking findings": "{} hat blockierende Befunde", "The review of {} failed": "Das Review von {} ist fehlgeschlagen",
    "The review of {} could not be written to GitHub": "Das Review von {} ließ sich nicht auf GitHub schreiben",
    "A comment with the command review in the pull request starts it again.":
        "Ein Kommentar mit dem Befehl review im Pull Request startet es neu.",
    "The GitHub App lacks a permission in {}": "Der GitHub App fehlt ein Recht in {}",
    "It needs “{}”.": "Sie braucht „{}“.", "Until then, what belongs to it only stands here.":
        "Bis dahin steht das, was dazugehört, nur hier.",
    "Until then, confidential findings only stand here. For private repositories, GitHub offers no drafts for them.":
        "Bis dahin stehen vertrauliche Befunde nur hier. Für private Repositories bietet GitHub keine Entwürfe dafür an.",
    "The GitHub App is not installed in {}": "Die GitHub App ist in {} nicht installiert",
    "The service can neither review nor write anything there.": "Der Dienst kann dort weder prüfen noch schreiben.",
    "{} has two settings files": "{} hat zwei Dateien mit Einstellungen",
    "Only {} counts, and {} has no effect.": "Nur {} zählt, {} hat keine Wirkung.",
    "Unknown settings in {}": "Unbekannte Einstellungen in {}", "The service leaves out: {}": "Der Dienst lässt weg: {}",
    "Open the review": "Review öffnen", "Open the repository": "Repository öffnen", "Open on GitHub": "Auf GitHub öffnen",
    "Grant on GitHub": "Auf GitHub erteilen", "Running now": "Läuft gerade", "{} so far.": "Bisher {}.",
    "It has just begun.": "Es hat gerade begonnen.", "still to come": "kommt noch",
    "Goes on between the reviews of pull requests.": "Läuft zwischen den Reviews von Pull Requests weiter.",
    "soft limit": "weiches Limit", "At a soft limit, a review that has begun is finished, and new ones wait.":
        "Bei einem weichen Limit läuft ein begonnenes Review fertig, und neue warten.",
    "In the Batch API since {}, at half the price.": "In der Batch API seit {}, zum halben Preis.",
    "Waits until the merge conflict is resolved.": "Wartet, bis der Merge-Konflikt gelöst ist.",
    "Waits for a limit until {}: {}": "Wartet auf ein Limit bis {}: {}",
    "An attempt failed. The next one comes at {}: {}": "Ein Versuch ist fehlgeschlagen. Der nächste kommt um {}: {}",
    "Waits until {}: {}": "Wartet bis {}: {}", "Waits for its turn.": "Wartet, bis es an der Reihe ist.",
    "Waits for further pushes until {}.": "Wartet bis {} auf weitere Pushes.",
    "Last reviews": "Letzte Reviews", "Older reviews": "Ältere Reviews", "Blocking": "Blockierend",
    "waiting": "wartet", "running": "läuft", "batch": "in der Batch API", "done": "fertig", "skipped": "übersprungen",
    "refused": "abgelehnt", "superseded": "ersetzt", "failed": "fehlgeschlagen", "before": "vor dem Start offen",
    "No blocking finding": "Kein blockierender Befund", "Blocking findings are open": "Blockierende Befunde sind offen",
    "{} of {} findings": "{} von {} Befunden", "Findings": "Befunde", "Clean code": "Clean Code",
    "None.": "Keine.", "Static analysers": "Statische Prüfer", "Analyser": "Prüfer", "Files": "Dateien",
    "Messages": "Meldungen", "ran": "gelaufen", "not installed": "nicht installiert",
    "Criteria of the OpenSSF": "Kriterien der OpenSSF", "Criterion": "Kriterium", "Note": "Hinweis",
    "Requirements": "Anforderungen", "Left out by the counter-check": "Von der Gegenprüfung verworfen", "Fixed since the last review": "Seit der letzten Prüfung behoben",
    "Stands since job {}.": "Offen seit Auftrag {}.",
    "Settled": "Erledigt", "All": "Alle", "Critical": "Kritisch", "High": "Hoch", "Medium": "Mittel", "Low": "Niedrig",
    "Show findings": "Befunde zeigen", "Critical, high and medium findings block. Low ones and remarks on clean code do not.":
        "Kritische, hohe und mittlere Befunde blockieren. Niedrige und Hinweise zu Clean Code nicht.",
    "{} lines, reviewed: {}": "{} Zeilen, geprüft: {}", "Read in this order": "In dieser Reihenfolge lesen",
    "This review": "Dieses Review", "Messages of the analysers": "Meldungen der Prüfer", "File": "Datei", "Message": "Meldung",
    "critical": "kritisch", "high": "hoch", "medium": "mittel", "low": "niedrig",
    "First reported by {}.": "Zuerst gemeldet von {}.", "Model": "Modell", "Commit": "Commit",
    "Input tokens": "Tokens Eingabe", "of them cached": "davon aus dem Cache",
    "Output tokens": "Tokens Ausgabe", "Cost per day, last {} days": "Kosten je Tag, letzte {} Tage",
    "Other models": "Andere Modelle", "Per day": "Je Tag", "Most on {}: {}.": "Am meisten am {}: {}.",
    "All days as a table": "Alle Tage als Tabelle", "Where it goes": "Wohin es geht", "Group the cost": "Kosten gruppieren",
    "By repository": "Nach Repository", "By model": "Nach Modell", "All numbers": "Alle Zahlen",
    "No cost in the last {} days": "Keine Kosten in den letzten {} Tagen",
    "{} in {} days, all of it for {}": "{} in {} Tagen, alles für {}",
    "{} in {} days, {}\N{NO-BREAK SPACE}% of it for {}": "{} in {} Tagen, davon {}\N{NO-BREAK SPACE}% für {}",
    "{} to {}. In this month, {} of {} are used.": "{} bis {}, in diesem Monat sind {} von {} verbraucht.",
    "Repositories": "Repositories", "Active": "Aktiv", "Paused since {}": "Pausiert seit {}", "Not activated": "Nicht aktiviert",
    "No repository is reviewed": "Kein Repository wird geprüft", "1 repository is reviewed": "1 Repository wird geprüft",
    "{} repositories are reviewed": "{} Repositories werden geprüft", "none is paused": "keines ist pausiert",
    "1 is paused": "1 ist pausiert", "{} are paused": "{} sind pausiert", "Reviewed by ClawDigger": "Von ClawDigger geprüft",
    "Results": "Ergebnisse", "Writes into pull requests": "Schreibt in Pull Requests",
    "Results only on this page": "Ergebnisse nur auf dieser Seite", "So far": "Bisher", "Offered": "Angeboten",
    "The GitHub App is installed here. Nothing is reviewed, written or paid until you activate one.":
        "Hier ist die GitHub App installiert. Nichts wird geprüft, geschrieben oder bezahlt, bis du eines aktivierst.",
    "Paused:": "Pausiert:",
    "Pull requests": "Pull Requests", "Cost, last {} days": "Kosten, letzte {} Tage", "Cost in total": "Kosten gesamt",
    "Details": "Details", "Pause": "Pausieren", "End the pause": "Pause beenden",
    "Nothing new is reviewed here.": "Hier wird nichts Neues geprüft.",
    "New pull requests and commands get a comment that says so.":
        "Neue Pull Requests und Befehle bekommen einen Kommentar, der das sagt.",
    "When the pause ends, the reviews that were left out in open pull requests start by themselves.":
        "Endet die Pause, starten die ausgelassenen Reviews offener Pull Requests von selbst.",
    "Pausing is not possible, because the web page cannot write to the volume control. See the installation guide.":
        "Pausieren ist nicht möglich, weil die Webseite nicht in das Volume control schreiben kann. Siehe Installationsanleitung.",
    "Activate, write to GitHub": "Aktivieren, auf GitHub schreiben", "Activate quietly": "Still aktivieren", "Deactivate": "Deaktivieren",
    "Update the list": "Liste aktualisieren", "The service asks GitHub for the list.": "Der Dienst holt die Liste von GitHub.",
    "Last update of the list: {}.": "Liste zuletzt aktualisiert: {}.",
    "The list could not be updated: {}": "Die Liste ließ sich nicht aktualisieren: {}",
    "The GitHub App is not installed here.": "Die GitHub App ist hier nicht installiert.",
    "Repositories in which you install the GitHub App appear here by themselves.":
        "Repositories, in denen du die GitHub App installierst, erscheinen hier von selbst.",
    "The service does nothing here. Once you activate the repository, it reviews new pull requests within your limits, "
    "obeys commands and writes both into the pull requests. If {} is missing, it opens a pull request for it. "
    "Pull requests that are open already are only reviewed after a command.":
        "Der Dienst tut hier nichts. Sobald du das Repository aktivierst, prüft er neue Pull Requests im Rahmen deiner "
        "Limits, befolgt Befehle und schreibt beides in die Pull Requests. Fehlt die Datei {}, öffnet er dafür einen Pull "
        "Request. Schon offene Pull Requests prüft er nur auf Befehl.",
    "Results only stand on this page, nothing is written on GitHub.":
        "Ergebnisse stehen nur auf dieser Seite, auf GitHub wird nichts geschrieben.",
    "Settings of the repository": "Einstellungen des Repositorys", "{} exists.": "{} ist vorhanden.",
    "The service does not know these entries in the settings of the repository and leaves them out. Either they are "
    "misspelt, or they need a newer version of the service.":
        "Der Dienst kennt diese Einträge in den Einstellungen des Repositorys nicht und lässt sie weg. Entweder sind sie "
        "falsch geschrieben, oder sie brauchen eine neuere Version des Dienstes.",
    "As long as there is an unknown entry under approve, only a person approves pull requests here.":
        "Solange unter approve ein unbekannter Eintrag steht, gibt hier nur ein Mensch Pull Requests frei.",
    "The service does not know these entries in clawdigger.yml and leaves them out. Either they are misspelt, or they "
    "need a newer version of the service. A restriction that is misspelt does not hold.":
        "Der Dienst kennt diese Einträge in clawdigger.yml nicht und lässt sie weg. Entweder sind sie falsch geschrieben, "
        "oder sie brauchen eine neuere Version des Dienstes. Eine falsch geschriebene Einschränkung gilt nicht.",
    "Line {}": "Zeile {}", "Unknown settings": "Unbekannte Einstellungen",
    "This repository has two settings files. Only {} counts, and {} has no effect.":
        "Dieses Repository hat zwei Dateien mit Einstellungen. Nur {} zählt, {} hat keine Wirkung.",
    "There is no {}, so the defaults hold.": "Es gibt keine {}, darum gelten die Vorgaben.",
    "The service has opened a pull request that adds {}:": "Der Dienst hat einen Pull Request geöffnet, der {} anlegt:",
    "Create the file on GitHub": "Datei auf GitHub anlegen", "Content to copy": "Inhalt zum Kopieren",
    "The service could not open a pull request for it: {}": "Der Dienst konnte keinen Pull Request dafür öffnen: {}",
    "The service looks for {} in a moment.": "Der Dienst sucht gleich nach {}.",
    "Commands": "Befehle", "Command": "Befehl", "Started by": "Ausgelöst von", "Times": "Anzahl", "Models": "Modelle",
    "automatic review": "automatisches Review", "ClawDigger": "ClawDigger", "not recorded": "nicht festgehalten",
    "Nothing has run yet.": "Noch ist nichts gelaufen.", "none": "keins",
    "Whole repository": "Ganzes Repository", "{}, whole repository": "{}, ganzes Repository", "web page": "Webseite",
    "whole repository": "ganzes Repository", "whole repository, deep": "ganzes Repository, deep",
    "Standard": "Standard", "Deep": "Deep", "Start": "Starten", "Do not start": "Nicht starten", "Stop": "Beenden",
    "Start now": "Jetzt starten", "Continue": "Fortsetzen",
    "{} parts are finished already and cost nothing again.": "{} Teile sind schon fertig und kosten nicht noch einmal.",
    "The last review ended after {} of {} parts. Continue only reviews the other {}, in the same commit {}, and adds them "
    "to the result. Here, too, you first see what it will probably cost.":
        "Das letzte Review endete nach {} von {} Teilen. Fortsetzen prüft nur die übrigen {}, im selben Commit {}, und "
        "ergänzt das Ergebnis. Auch hier siehst du zuerst, was es voraussichtlich kostet.",
    "offered": "nicht bestätigt", "Parts": "Teile", "Not reviewed, too large": "Nicht geprüft, zu groß",
    "Reviews all files as they are now. First you see what it will probably cost, and it only starts when you confirm "
    "that.":
        "Prüft alle Dateien so, wie sie jetzt sind. Zuerst siehst du, was es voraussichtlich kostet, und es startet erst, "
        "wenn du das bestätigst.",
    "The result only stands here, because the service writes nothing on GitHub for this repository.":
        "Das Ergebnis steht nur hier, weil der Dienst für dieses Repository nichts auf GitHub schreibt.",
    "The result also becomes an issue on GitHub. What could be a security hole is not in it, but in a private draft of a "
    "security advisory, or only here if GitHub does not allow one.":
        "Das Ergebnis kommt auch als Issue auf GitHub. Was eine Sicherheitslücke sein könnte, steht nicht darin, sondern "
        "in einem privaten Entwurf einer Security Advisory, oder nur hier, wenn GitHub keinen zulässt.",
    "or {} with the Batch API": "oder {} über die Batch API",
    "Use the Batch API: half the price, but it takes many hours":
        "Batch API nutzen: halber Preis, dauert aber viele Stunden",
    "Finished by about (optional)": "Fertig bis etwa (freiwillig)",
    "If batches would take too long for this time, the rest goes on without them. That costs more, at most about as "
    "much as without the Batch API. The limits still hold.":
        "Dauern Batches für diese Uhrzeit zu lange, läuft der Rest rechtzeitig ohne sie weiter. Das kostet mehr, höchstens "
        "etwa so viel wie ohne Batch API. Die Limits gelten weiter.",
    "finished by about {}": "fertig bis etwa {}",
    "Start scheduled": "Geplant starten", "Start at this time": "Zu dieser Zeit starten",
    "The review starts when this time comes next, and reviews the commit named above.":
        "Das Review startet, wenn es das nächste Mal so spät ist, und prüft den oben genannten Commit.",
    "Starts at {}": "Startet um {}", "with the Batch API": "über die Batch API",
    "Issue {}": "Issue {}", "Draft of a security advisory": "Entwurf einer Security Advisory", "On GitHub": "Auf GitHub",
    "is being written": "wird geschrieben", "could not be written": "ließ sich nicht schreiben",
    "Confidential findings only stand here: {}": "Vertrauliche Befunde stehen nur hier: {}",
    "confidential": "vertraulich",
    "The service counts the files. The estimate appears here in a moment.":
        "Der Dienst zählt die Dateien. Gleich erscheint hier die Schätzung.",
    "The service has not taken the order yet.": "Der Dienst hat den Auftrag noch nicht übernommen.",
    "About {}": "Rund {}", "{} lines in {} parts, commit {}, {}": "{} Zeilen in {} Teilen, Commit {}, {}",
    "It uses the same limits as the reviews of pull requests. If they are used up, it waits between two parts and goes "
    "on by itself. Reviews of pull requests come first, but then also have to wait for the limits.":
        "Es zählt zu denselben Limits wie die Reviews von Pull Requests. Sind sie verbraucht, wartet es zwischen zwei "
        "Teilen und läuft von selbst weiter. Reviews von Pull Requests kommen zuerst dran, müssen dann aber auch auf die "
        "Limits warten.",
    "{} of {} parts are finished, {} of about {}.": "{} von {} Teilen sind fertig, {} von rund {}.",
    "Stop at once": "Sofort stoppen", "What is the difference?": "Was ist der Unterschied?",
    "No new part begins. Parts that have begun are still finished, which goes on to cost money and can take hours with "
    "the Batch API.":
        "Es beginnt kein neuer Teil. Begonnene Teile laufen noch fertig. Das kostet weiter Geld und kann mit der Batch API "
        "Stunden dauern.",
    "Parts that have begun are given up, too. What they have cost is lost. Waiting batches are taken back and only cost "
    "something if the model is already working on them.":
        "Auch begonnene Teile werden aufgegeben. Was sie gekostet haben, ist verloren. Wartende Batches werden "
        "zurückgenommen und kosten nur etwas, wenn das Modell schon daran arbeitet.",
    "Finished parts become the result either way.": "Fertige Teile werden in beiden Fällen zum Ergebnis.",
    "Last time:": "Zuletzt:",
    "Repository": "Repository", "Total": "Summe", "Day": "Tag", "This page does not exist.": "Diese Seite gibt es nicht.",
    "Sign in": "Anmelden", "Sign out": "Abmelden", "Signed in as {}": "Angemeldet als {}", "Menu": "Menü",
    "Skip the menu": "Menü überspringen", "Colours": "Farben", "Auto": "Auto", "Light": "Hell", "Dark": "Dunkel",
    "Sign in with GitHub": "Mit GitHub anmelden", "Name": "Name",
    "Password": "Passwort", "or": "oder", "Sponsor": "Sponsern", "{} stars": "{} Sterne", "ClawDigger on GitHub": "ClawDigger auf GitHub",
    "Access tokens": "Token", "Your access tokens": "Deine Token", "New access token": "Neues Token", "Create": "Anlegen", "Revoke": "Sperren", "Ends": "Endet",
    "MCP server": "MCP-Server", "No access": "kein Zugriff", "Read": "nur lesen", "Read and write": "lesen und schreiben",
    "Change": "Ändern", "Save": "Speichern", "also confidential findings": "auch vertrauliche Befunde",
    "Created: {}. Ends: {}.": "Angelegt: {}. Endet: {}.", "Back to the access tokens": "Zurück zu den Token",
    "The token ends at once. This cannot be undone.": "Das Token endet sofort. Das lässt sich nicht rückgängig machen.",
    "With read and write, a token can pause repositories, estimate the review of a whole repository and stop it. Everything that "
    "costs money also needs a budget.":
        "Mit lesen und schreiben kann ein Token Repositories pausieren und das Review eines ganzen Repositorys schätzen lassen "
        "oder stoppen. Alles, was Geld kostet, braucht zusätzlich ein Budget.",
    "With a budget, a token can start reviews, end pauses and activate repositories. Only the reviews that it starts itself count "
    "for the budget. The limits of the server hold as well. 0: it cannot start any.":
        "Mit einem Budget kann ein Token Reviews starten, Pausen beenden und Repositories aktivieren. Nur Reviews, die es selbst "
        "startet, zählen gegen das Budget. Die Limits des Servers gelten auch. 0: Es kann keine starten.",
    "Budget": "Budget", "Budget per month in dollars": "Budget je Monat in Dollar",
    "{} of {} this month": "{} von {} in diesem Monat",
    "all": "alle", "no longer valid": "gilt nicht mehr", "All repositories, also later ones":
        "Alle Repositories, auch spätere", "May also read confidential findings":
        "Darf auch vertrauliche Befunde lesen", "Valid for how many days": "Gültig für wie viele Tage",
    "Programs use the API with them, and language models the MCP server. You only see your own ones.":
        "Programme nutzen damit die API, Sprachmodelle den MCP-Server. Du siehst hier nur deine eigenen.",
    "Without this, a token only learns that there are findings that could be security holes. A language model that reads them "
    "sends them to its provider.":
        "Ohne das erfährt ein Token nur, dass es Befunde gibt, die Sicherheitslücken sein könnten. Liest ein Sprachmodell "
        "sie, gehen sie an dessen Anbieter.",
    "There are only access tokens if the web page has a sign-in. See the installation guide.":
        "Token gibt es nur, wenn die Webseite eine Anmeldung hat. Siehe Installationsanleitung.",
    "Give a name, a number of days up to {}, access to the API or the MCP server, a budget up to {} dollars and at least one "
    "repository.":
        "Gib einen Namen, eine Zahl von Tagen bis {}, Zugriff auf die API oder den MCP-Server, ein Budget bis {} Dollar und "
        "mindestens ein Repository an.",
    "Copy": "Kopieren", "Copied": "Kopiert", "Please copy it by hand": "Bitte von Hand kopieren",
    "Copy the token now. Nobody can see it again later.": "Kopiere das Token jetzt. Später kann es niemand mehr sehen.",
    "Version {}": "Version {}", "up to date": "aktuell", "Update to {} available": "Update auf {} verfügbar",
    "The web page does not answer at the moment. What you see may be out of date.":
        "Die Webseite antwortet gerade nicht. Was du siehst, kann veraltet sein.",
    "The name or the password is wrong.": "Der Name oder das Passwort ist falsch.",
    "Too many wrong passwords. Wait {} seconds.": "Zu viele falsche Passwörter. Warte {} Sekunden.",
    "This sign-in has expired. Please start again.": "Diese Anmeldung ist abgelaufen. Bitte beginne noch einmal.",
    "GitHub has not confirmed the sign-in.": "GitHub hat die Anmeldung nicht bestätigt.",
    "GitHub has not confirmed the sign-in. The log of the web page says why.":
        "GitHub hat die Anmeldung nicht bestätigt. Der Grund steht im Log der Webseite.",
    "The GitHub account {} may not sign in here. Its number is {}.":
        "Das GitHub-Konto {} darf sich hier nicht anmelden. Seine Nummer ist {}.",
}


class Frame:
    """What all pages have in common, and the page for signing in, which needs no database."""

    def __init__(self, language: str, person: str = "", stars: int | None = None, theme: str = THEMES[0]) -> None:
        self.language, self._person, self._stars = language, person, stars
        self._theme = theme if theme in THEMES else THEMES[0]

    def _t(self, text: str, *values: object) -> str:
        """A text of this file in the language of the reader. ``values`` are escaped."""
        return self._around(text, *(_e(str(value)) for value in values))

    def _around(self, text: str, *pieces: str) -> str:
        """The same for ``pieces`` that are HTML already, such as links."""
        return _e(_GERMAN.get(text, text) if self.language == "de" else text).format(*pieces)

    def html(self, title: str, body: str, refresh: int = 0, signed_in: bool = True, tab: str = "",
             live: bool = True) -> str:
        """``refresh``: seconds until a browser without scripts loads the page again, 0: never.

        ``signed_in``: whether it is for people who may see everything. Only they get the menu, the version and news.
        ``tab``: address of the entry in the menu to which the page belongs. ``live``: whether it updates itself.

        @relation(REV-092, scope=function)
        """
        again = f'<noscript><meta http-equiv="refresh" content="{refresh}"></noscript>' if refresh else ""
        if signed_in and live:
            again += '<script src="/web.js" defer></script>'
        text = self._t("The web page does not answer at the moment. What you see may be out of date.")
        stale = f'<p id="stale" class="warn" role="status" data-text="⚠ {text}"></p>' if signed_in else ""
        skip = f'<a class="skip" href="#main">{self._t("Skip the menu")}</a>' if signed_in else ""
        header = f'<header>{self._menu(tab, live) if signed_in else ""}{self._project()}</header>'
        return (
            f'<!DOCTYPE html><html lang="{self.language}" data-theme="{self._theme}"><head><meta charset="utf-8">{again}'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title} - ClawDigger</title><link rel="stylesheet" href="/web.css">'
            f'<link rel="icon" type="image/png" href="/logo.png"></head><body class="{"inside" if signed_in else "outside"}">'
            f'{skip}{header}{stale}<main id="main">{body}</main></body></html>')

    def _menu(self, tab: str, live: bool) -> str:
        current = ' aria-current="true"'
        tabs = "".join(
            f'<a href="{address}"{current if address == tab else ""}>{self._t(name)}{self._count(address)}</a>'
            for address, name in self._tabs().items())
        person = (f'<form class="person" method="post" action="/sign-out"><span>{self._t("Signed in as {}", self._person)}</span>'
                  f'<button class="link">{self._t("Sign out")}</button></form>') if self._person else ""
        # A page that does not update itself would lose what it shows.
        foot = (self._themes() if live else "") + self._version() + person
        return (f'<div class="shaft"><div class="brand">{marks.BRAND}<strong>ClawDigger</strong></div>'
                f'<nav aria-label="{self._t("Menu")}">{tabs}</nav><div class="foot">{foot}</div></div>')

    def _themes(self) -> str:
        """@relation(REV-952, scope=function)"""
        names = {"auto": "Auto", "light": "Light", "dark": "Dark"}
        buttons = "".join(f'<button name="theme" value="{theme}" aria-pressed="{str(theme == self._theme).lower()}">'
                          f"{self._t(names[theme])}</button>" for theme in THEMES)
        return f'<form class="seg" method="post" action="{THEME}" aria-label="{self._t("Colours")}">{buttons}</form>'

    def _tabs(self) -> dict[str, str]:
        return _TABS

    def _count(self, _address: str) -> str:
        """A number next to an entry of the menu."""
        return ""

    def _version(self) -> str:
        """Nothing for people who have not signed in, because it would tell them which holes are still open."""
        return ""

    def _project(self) -> str:
        """Links to the project itself. @relation(REV-059, scope=function)"""
        stars = "" if self._stars is None else (
            f'<a {_out(project.REPOSITORY + "/stargazers")} aria-label="{self._t("{} stars", self._stars)}">'
            f'★ {self._number(self._stars)}</a>')
        links = (f'<a {_out(project.REPOSITORY)} aria-label="{self._t("ClawDigger on GitHub")}">{_GITHUB_LOGO}GitHub</a>'
                 f'{stars}<a {_out(project.PAGES)}>Pages</a><a {_out(project.SPONSOR)}>♥ {self._t("Sponsor")}</a>')
        return f'<div class="project">{links}</div>'

    def _number(self, value: float, digits: int = 0) -> str:
        text = f"{value:,.{digits}f}"
        return text.translate(str.maketrans(",.", ".,")) if self.language == "de" else text

    def sign_in(self, ways: SignIn, error: SignInError | None = None) -> str:
        """@relation(REV-057, scope=function)"""
        title = self._t("Sign in")
        parts = ['<div class="box"><img src="/logo.png" alt="" width="112" height="112"><h1>ClawDigger</h1>']
        if error:
            parts.append(f'<p class="alert" role="alert">{self._t(error.text, *error.values)}</p>')
        if ways.has_password:
            parts.append(
                '<form method="post" action="/sign-in">'
                f'<label>{self._t("Name")}<input name="name" autocomplete="username" autocapitalize="none" required '
                f'autofocus></label><label>{self._t("Password")}<input name="password" type="password" '
                f'autocomplete="current-password" required></label><button class="main">{title}</button></form>')
        if ways.has_password and ways.github:
            parts.append(f'<div class="or">{self._t("or")}</div>')
        if ways.github:
            # With the whole address, because GitHub sends the browser back there, and cookies belong to one name.
            parts.append(f'<a class="button github" href="{_e(ways.address)}{signin.START}">{_GITHUB_LOGO}'
                         f'{self._t("Sign in with GitHub")}</a>')
        parts.append("</div>")
        return self.html(title, "".join(parts), signed_in=False)


class Page(Frame):
    """Builds the pages for one request."""

    def __init__(self, settings: Settings, store: Store, language: str, now: float, creator: Creator | None = None,
                 stars: int | None = None, newest: str | None = None, theme: str = THEMES[0]) -> None:
        super().__init__(language, creator.name if creator else "", stars, theme)
        self._creator = creator
        self._newest = newest
        self._settings, self._store, self._now = settings, store, now
        self._control = Control(settings.control)
        self._repositories = Repositories(settings, self._control)
        self._tokens = Tokens(settings.tokens)
        self._texts = Texts("German" if language == "de" else "English")

    def _tabs(self) -> dict[str, str]:
        return _TABS | ({TOKENS: "Access tokens"} if self._tokens.possible else {})

    @cached_property
    def _needs(self) -> list[Need]:
        return needs.find(self._settings, self._store, self._control, self._repositories, self._now)

    def _count(self, address: str) -> str:
        name, count = {"/": ("Needs a person", len(self._needs)),
                       "/repositories": ("Active", len(self._repositories.active()))}.get(address, ("", 0))
        return f'<span class="count"><span class="unseen">{self._t(name)}: </span>{count}</span>' if count else ""

    def _version(self) -> str:
        """@relation(REV-091, scope=function)"""
        own = version("clawdigger")
        newer = project.is_newer(self._newest, own)
        shown = f'<span>{self._t("Version {}", own)}{"" if newer is not False else ", " + self._t("up to date")}</span>'
        if newer:
            shown += (f'<a class="update" {_out(f"{project.REPOSITORY}/releases/tag/v{self._newest}")}>'
                      f'{self._t("Update to {} available", self._newest)}</a>')
        return f'<div class="version">{shown}</div>'

    def _dollars(self, value: float) -> str:
        return f"{self._number(value, 2)} $"

    def _time(self, at: float) -> str:
        shown = datetime.fromtimestamp(at)
        if shown.date() == datetime.fromtimestamp(self._now).date():
            return f"{shown:%H:%M}"
        return f"{shown:%d.%m.%Y %H:%M}" if self.language == "de" else f"{shown:%Y-%m-%d %H:%M}"

    def missing(self) -> str:
        text = self._t("This page does not exist.")
        return self.html(text, _head(text))

    def _section(self, key: str, title: str, content: str, beside: str = "") -> str:
        """``title`` is a text of this file, ``beside`` stands in the line of the heading."""
        heading = f'<h2 id="{key}">{self._t(title)}</h2>'
        if beside:
            heading = f'<div class="row apart">{heading}{beside}</div>'
        return f'<section aria-labelledby="{key}">{heading}{content}</section>'

    def _none(self, text: str) -> str:
        return f'<p class="quiet">{self._t(text)}</p>'

    def _item(self, mark: str, heading: str, text: str, action: str = "") -> str:
        """An entry of a list: what it is, what is known about it, and what a person can do."""
        return f"<li>{mark}<div><h3>{heading}</h3>{text}</div>{f'<div class="row">{action}</div>' if action else ''}</li>"

    def _to(self, address: str, text: str, about: str = "", main: bool = False) -> str:
        """A link that looks like a button. ``about`` is escaped already and tells links with the same text apart."""
        label = f' aria-label="{self._t(text)}: {about}"' if about else ""
        kind = "button main" if main else "button"
        if address.startswith("/"):
            return f'<a class="{kind}" href="{address}"{label}>{self._t(text)}</a>'
        return f'<a class="{kind}" {_out(address)}{label}>{self._t(text)}{marks.OUT}</a>'

    # Overview ------------------------------------------------------------

    def overview(self, before: int | None) -> str:
        """@relation(REV-040, scope=function)"""
        if before is not None:
            title = self._t("Older reviews")
            crumb = f'<p><a href="/">{self._t("Overview")}</a></p>'
            return self.html(title, _head(title, above=crumb) + self._reviews(before, "/"), tab="/")
        queue = self._store.queue()
        # A whole repository only waits between two parts if there is a reason, such as a pause or a limit.
        running = [job for job in queue if job.state == "running" or not job.number and job.model and not job.reason]
        waiting = [job for job in queue if job not in running]
        work = "".join((
            self._section("needs", "Needs a person", self._needed()),
            self._section("running", "Running now", "".join(map(self._running, running)) or self._none("Nothing is running.")),
            self._section("queue", "Queue", self._queue(waiting))))
        service, life = self._service(bool(running), bool(waiting))
        body = (_head(f"{service} {self._people()}", life + self._paused())
                + f'<div class="cols"><div class="stack wide-gap">{work}</div>{self._section("limits", "Limits", self._limits())}</div>'
                + self._section("reviews", "Last reviews", self._reviews(None, "/")))
        return self.html(self._t("Overview"), body, refresh=5 if self._control.starts() else 60, tab="/")

    def _service(self, running: bool, waiting: bool) -> tuple[str, str]:
        """What the service does, in one sentence, and a line below it about its last sign of life."""
        last = self._store.last_sign_of_life("poll")
        if last is None:
            return self._t("The service has not asked GitHub yet."), ""
        if not self._store.is_alive(self._now, self._settings.poll_seconds):
            text = self._t("It was last active at {}. What stands here may be out of date.", self._time(last))
            return self._t("The service does not answer."), f'<p class="warn">⚠ {text}</p>'
        work = self._t("Reviews are running." if running else "Reviews are waiting." if waiting else "Nothing is running.")
        text = self._t("The service last asked GitHub at {}. This page updates itself.", self._time(last))
        return work, f'<p class="quiet">{text}</p>'

    def _people(self) -> str:
        """How many things need a person, in one sentence. @relation(REV-950, scope=function)"""
        count = len(self._needs)
        return self._t(_COUNTS[count]) if count < len(_COUNTS) else self._t("{} things need a person.", count)

    def _paused(self) -> str:
        names = [name for name in self._repositories.active() if self._control.paused_since(name) is not None]
        links = ", ".join(f'<a href="{address_of(name)}">{_e(name)}</a>' for name in names)
        return f'<p>{self._t("Paused:")} {links}. {self._t("Nothing new is reviewed there.")}</p>' if names else ""

    def _needed(self) -> str:
        if not self._needs:
            return self._none("Nothing.")
        shown = "".join(map(self._need, self._needs[:FIRST]))
        rest = "".join(map(self._need, self._needs[FIRST:]))
        note = ("" if all(need.kind != needs.BLOCKING for need in self._needs) else
                f"""<p class="quiet small">{self._t("ClawDigger does not know here whether somebody has merged or closed a pull "
                                                    "request since its last review. After {} days, it is not listed any more.",
                                                    needs.DAYS)}</p>""")
        more = (f'<details><summary>{self._t("{} more", len(self._needs) - FIRST)}</summary><ul class="lines">{rest}</ul></details>'
                if rest else "")
        return f'<ul class="lines">{shown}</ul>{more}{note}'

    def _need(self, need: Need) -> str:
        """@relation(REV-950, scope=function)"""
        name = self._name(need.repository, need.number)
        review, repository = f"/jobs/{need.job}", address_of(need.repository)
        linked = f'<a href="{review if need.job else repository}">{name}</a>'
        here = self._to(repository, "Open the repository", name)
        if need.kind == needs.BLOCKING:
            total = sum(need.levels.values())
            if need.pending is None or need.pending >= total:
                mark = marks.layers(next((level for level in reversed(marks.LAYERS) if need.levels.get(level)), "medium"))
                counts = ", ".join(f"{need.levels[level]} {self._t(level)}" for level in BLOCKING if need.levels.get(level))
            else:  # the service only stores how many are settled, and not which ones
                mark, counts = marks.ALERT, self._t("{} of {} findings are still open", need.pending, total)
            return self._item(mark, self._around("{} has blocking findings", linked),
                              f'<p class="quiet">{f"{counts}: " if counts else ""}{_e(need.title)}</p>',
                              self._to(review, "Open the review", name))
        if need.kind in (needs.FAILED, needs.UNWRITTEN):
            failed = need.kind == needs.FAILED
            text = f'<p class="quiet">{_e(plain(need.reason))}</p>'
            # Nobody reads commands where the service writes nothing, and a pause refuses them.
            if (failed and need.number and self._repositories.publishes(need.repository)
                    and self._control.paused_since(need.repository) is None):
                text += f'<p class="quiet">{self._t("A comment with the command review in the pull request starts it again.")}</p>'
            return self._item(
                marks.ALERT, self._around("The review of {} failed" if failed else "The review of {} could not be written to GitHub", linked), text,
                here if failed and not need.number else self._to(review, "Open the review", name))
        if need.kind == needs.PERMISSION:
            text = self._t("It needs “{}”.", need.reason) + " " + self._t(
                "Until then, confidential findings only stand here. For private repositories, GitHub offers no drafts for them."
                if need.job else "Until then, what belongs to it only stands here.")
            return self._item(marks.LOCK, self._around("The GitHub App lacks a permission in {}", linked), f'<p class="quiet">{text}</p>',
                              self._to(f"{self._settings.url}/{quote(need.repository)}/settings/installations", "Grant on GitHub", name))
        if need.kind == needs.NOT_INSTALLED:
            return self._item(marks.LOCK, self._around("The GitHub App is not installed in {}", linked),
                              self._none("The service can neither review nor write anything there."), here)
        if need.kind == needs.TWO_FILES:
            text = self._t("Only {} counts, and {} has no effect.", *need.files)
            return self._item(marks.FILE, self._around("{} has two settings files", linked), f'<p class="quiet">{text}</p>', here)
        if need.kind == needs.UNKNOWN:
            names = ", ".join(f"<code>{_e(entry.name)}</code>" for entry in need.unknown[:SOME])
            names += f", {self._t('{} more', len(need.unknown) - SOME)}" if len(need.unknown) > SOME else ""
            return self._item(marks.FILE, self._around("Unknown settings in {}", linked),
                              f'<p class="quiet">{self._around("The service leaves out: {}", names)}</p>', here)
        return self._item(marks.FILE, self._t("Unknown settings in {}", "clawdigger.yml"), self._unknown(need.unknown, _OWN_UNKNOWN))

    def _running(self, job: Job) -> str:
        """@relation(REV-040, REV-951, scope=function)"""
        so_far = self._t("{} so far.", self._dollars(self._store.cost(job)))
        if job.number:
            return (f'<div class="stack"><div><h3>{self._link(job)}</h3><p class="quiet">{_e(job.title)}</p>'
                    f'<p class="quiet">{so_far}</p></div>{self._steps(job)}</div>')
        return (f'<div class="stack"><div><h3>{self._link(job)}</h3><p class="quiet">{self._so_far(job)} '
                f'{self._t("Goes on between the reviews of pull requests.")}</p></div>{self._parts(job)}</div>')

    def _so_far(self, job: Job) -> str:
        count = self._store.parts(job)
        return self._t("{} of {} parts are finished, {} of about {}.", count["done"], count["total"],
                       self._dollars(self._store.cost(job)), self._dollars(job.estimate))

    def _parts(self, job: Job) -> str:
        count = self._store.parts(job)
        return marks.parts(count["done"], count["total"])

    def _steps(self, job: Job) -> str:
        """What is done, what runs and what is still to come. @relation(REV-951, scope=function)"""
        progress = self._store.progress(job)
        if progress is None:
            return self._none("It has just begun.")
        items = []
        for number, step in enumerate(progress.steps):
            name = _e(self._texts(step))
            if number == progress.done:
                items.append(f'<li class="now" aria-current="step"><i></i><span><strong>{name}</strong><br>{self._t("running")}</span></li>')
            else:
                kind, state = ("done", "done") if number < progress.done else ("todo", "still to come")
                items.append(f'<li class="{kind}"><i></i><span>{name}<span class="unseen">: {self._t(state)}</span></span></li>')
        count, dropped = len(progress.found) + len(progress.dropped), len(progress.dropped)
        found = "" if not count else (
            self._texts("Candidates: {}, dropped: {}", count, dropped) if progress.decided
            else self._texts("Candidates so far, before the counter-check: {}", count))
        return f'<ol class="steps">{"".join(items)}</ol>' + (f'<p class="quiet small">{_e(found)}</p>' if found else "")

    def _limits(self) -> str:
        items = []
        for window in limits.windows(self._settings.limits, self._store.spent(), self._now):
            until = self._t("not begun")
            if window.resets_at:
                until = f'{self._t("resets {}", self._time(window.resets_at))} <span class="line">{self._left(window)}</span>'
            of = self._around("{} of {}", f"<strong>{self._dollars(window.used)}</strong>", self._dollars(window.limit))
            items.append(f'<li><div class="row apart"><span class="first">{self._t(window.name)}</span>'
                         f'<span class="small">{self._t("soft limit")}</span></div><p class="used">{of}</p>'
                         f'{marks.tunnel(window.used / window.limit)}<p class="quiet small">{until}</p></li>')
        text = self._t("At a soft limit, a review that has begun is finished, and new ones wait.")
        return f'<ul class="limits">{"".join(items)}</ul><p class="quiet small">{text}</p>'

    def _left(self, window: limits.Window) -> str:
        """How long the window still lasts: for the month only the days of the calendar, until its last hours.

        @relation(REV-093, scope=function)
        """
        assert window.resets_at
        days = (datetime.fromtimestamp(window.resets_at).date() - datetime.fromtimestamp(self._now).date()).days
        if window.name == "month" and days:
            return self._t("(in {})", self._t("{} day" if days == 1 else "{} days", days))
        hours, minutes = divmod(max(1, math.ceil((window.resets_at - self._now) / 60)), 60)
        days, hours = divmod(hours, 24)
        parts = [(days, "d"), (hours, "h"), (minutes, "m")]
        while len(parts) > 1 and not parts[0][0]:
            del parts[0]
        return self._t("(in {})", " ".join(f"{value}{unit}" for value, unit in parts))

    def _queue(self, jobs: Iterable[Job]) -> str:
        items = [self._item(marks.CLOCK, self._link(job), f"<p>{_e(job.title) if job.number else self._so_far(job)}</p>"
                            f'<p class="quiet">{self._waits(job)}</p>', self._start(job)) for job in jobs]
        return f'<ul class="lines">{"".join(items)}</ul>' if items else self._none("Nothing is waiting.")

    def _waits(self, job: Job) -> str:
        """In one sentence, what a job in the queue waits for."""
        at, reason = self._time(job.ready_at), plain(job.reason)
        if job.state == "batch" and job.reason in ("", IN_BATCH):
            return self._t("In the Batch API since {}, at half the price.", self._time(job.batch_since or job.created))
        if job.reason == CONFLICT:
            return self._t("Waits until the merge conflict is resolved.")
        if job.reason.startswith(LIMIT):
            return self._t("Waits for a limit until {}: {}", at, reason)
        if waits_for_attempt(vars(job)):
            return self._t("An attempt failed. The next one comes at {}: {}", at, reason)
        if reason:
            return self._t("Waits until {}: {}", at, reason)
        if job.ready_at <= self._now:
            return self._t("Waits for its turn.")
        return self._t("Starts at {}" if job.requested or not job.number else "Waits for further pushes until {}.", at)

    def _start(self, job: Job) -> str:
        """The button, if it can start the review.

        @relation(REV-072, scope=function)
        """
        if (not can_start_now(vars(job), self._now) or job.repository not in self._repositories.active()
                or not self._control.possible or self._control.paused_since(job.repository) is not None):
            return ""
        if job.id in self._control.starts():
            return self._none("The service has not taken the order yet.")
        button = self._button("start", "Start now", about=self._name(job.repository, job.number))
        return f'<form class="switch" method="post" action="/jobs/{job.id}">{button}</form>'

    def _reviews(self, before: int | None, address: str, repository: str | None = None) -> str:
        found = self._store.finished(PAGE + 1, before, repository and (repository,))
        levels = self._store.levels([row["id"] for row in found[:PAGE]])
        rows = []
        for row in found[:PAGE]:
            done = row["state"] == "done"
            result = self._state_of(row["state"], row["reason"])
            if done:
                result = self._verdict(row["verdict"], short=True)
            title = f'<a href="/jobs/{row["id"]}">{self._name(row["repository"], row["number"])}</a>' + (
                f'<br>{_e(row["title"])}' if row["number"] else "")
            rows.append([title, result, self._levels(levels.get(row["id"], {})) if done else "",
                         self._number(row["lines"]) if done else "", self._dollars(row["dollars"]) if row["dollars"] else "",
                         self._time(row["at"])])
        if not rows:
            return self._none("No reviews yet.")
        older = (f'<p><a href="{address}?before={found[PAGE - 1]["id"]}">{self._t("Older reviews")}</a></p>'
                 if len(found) > PAGE else "")
        return self._table(("Pull request", "Result", "Findings", "Lines", "Cost", "Date"), rows, right=(3, 4, 5), bare=(1,)) + older

    def _state_of(self, state: str, reason: str) -> str:
        return f'<span class="first">{self._t(state)}{f": {_e(plain(reason))}" if reason else ""}</span>'

    def _levels(self, levels: Mapping[str, int]) -> str:
        """How many findings there are of each severity. @relation(REV-953, scope=function)"""
        shown = [f'<span>{marks.layers(level)}{levels[level]} {self._t(level)}</span>'
                 for level in reversed(marks.LAYERS) if levels.get(level)]
        if levels.get(CLEAN_CODE):
            shown.append(f"<span>{levels[CLEAN_CODE]} {self._t('Clean code')}</span>")
        return f'<span class="levels">{"".join(shown)}</span>' if shown else self._t("None.")

    def _verdict(self, verdict: str, short: bool = False) -> str:
        if verdict == "clear":
            return f'<span class="verdict">{marks.TICK}<span>{self._t("No blocking finding")}</span></span>'
        text = self._t("Blocking" if short else "Blocking findings are open")
        return f'<span class="verdict stop">{marks.CROSS}<span>{text}</span></span>'

    def _name(self, repository: str, number: int) -> str:
        """Of a pull request or a whole repository, escaped. Without a number, only the repository."""
        return f"{_e(repository)}#{number}" if number else _e(repository)

    def _link(self, job: Job) -> str:
        link = f'<a href="/jobs/{job.id}">{self._name(job.repository, job.number)}</a>'
        return link if job.number else self._around("{}, whole repository", link)

    def _table(self, heads: Sequence[str], rows: Iterable[Sequence[str]], right: tuple[int, ...] = (),
               bare: tuple[int, ...] = (), narrow: bool = False, total: bool = False) -> str:
        """On a narrow screen every row becomes a block. Then each cell says what it is, except those in ``bare``.

        ``narrow`` tables fit there as they are. ``total``: the last row is the sum of the others.
        """
        def kind(number: int) -> str:
            return ' class="right"' if number in right else ""

        def cell(number: int, text: str) -> str:
            if not number:
                return f'<th scope="row">{text}</th>'
            label = f' data-label="{self._t(heads[number])}:"' if heads[number] and number not in bare and text else ""
            return f"<td{kind(number)}{label}>{text}</td>"

        head = "".join(f'<th scope="col"{kind(n)}>{self._t(text) or "<br>"}</th>' for n, text in enumerate(heads))
        body = "".join("<tr>" + "".join(cell(n, text) for n, text in enumerate(row)) + "</tr>" for row in rows)
        kinds = f"{'narrow' if narrow else 'blocks'}{' total' if total else ''}"
        return f'<div class="wide"><table class="{kinds}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'

    # Repositories ----------------------------------------------------------

    def _state(self, repository: str) -> str:
        """A mark and a few words."""
        if repository not in self._repositories.active():
            return f'<span class="state">{marks.OFFERED}{self._t("Not activated")}</span>'
        if self._control.found().is_missing(repository):
            return f'<span class="state">{marks.ALERT}{self._t("The GitHub App is not installed here.")}</span>'
        since = self._control.paused_since(repository)
        if since is None:
            return f'<span class="state">{marks.TICK}{self._t("Active")}</span>'
        return f'<span class="state">{marks.PAUSE}{self._t("Paused since {}", self._time(since))}</span>'

    def _warning(self, repository: str) -> str:
        """For the list of repositories. The page of the repository has the details."""
        setup = self._control.setup(repository)
        return f'<br><span class="state">{marks.FILE}{self._t("Unknown settings")}</span>' if setup and setup.unknown else ""

    def _results(self, repository: str) -> str:
        return self._t("Writes into pull requests" if self._repositories.publishes(repository) else "Results only on this page")

    def repositories(self) -> str:
        """@relation(REV-048, REV-085, scope=function)"""
        totals = self._store.totals(limits.first_day(self._now))
        active, offered = self._repositories.active(), self._repositories.inactive()
        paused = sum(self._control.paused_since(name) is not None for name in active)
        reviewed = len(active) - paused
        title = ", ".join((
            self._t("No repository is reviewed" if not reviewed else "1 repository is reviewed" if reviewed == 1 else
                    "{} repositories are reviewed", reviewed),
            self._t("none is paused" if not paused else "1 is paused" if paused == 1 else "{} are paused", paused)))
        body = _head(title, self._search()) + self._section(
            "active", "Reviewed by ClawDigger", self._active(active, totals) if active else self._none("None."))
        if offered:
            text = self._t("The GitHub App is installed here. Nothing is reviewed, written or paid until you activate one.")
            body += self._section("offered", "Offered", f'<p class="quiet">{text}</p><ul class="lines">'
                                  + "".join(self._offer(name, totals.get(name)) for name in offered) + "</ul>")
        return self.html(self._t("Repositories"), body, refresh=5 if self._control.is_searching else 0, tab="/repositories")

    def _active(self, names: Iterable[str], totals: Mapping[str, Mapping[str, Any]]) -> str:
        rows = []
        for name in names:
            (_, reviews), (_, pulls), (_, recent), (_, total) = self._figures(totals.get(name))
            rows.append([f"<strong>{_e(name)}</strong><br>{self._state(name)}{self._warning(name)}", self._results(name),
                         reviews, pulls, recent, total, f'<div class="row">{self._pause(name)}{self._details(name)}</div>'])
        return self._table(("Repository", "Results", *(head for head, _ in self._figures(None)), ""), rows, right=(2, 3, 4, 5), bare=(1,))

    def _details(self, name: str) -> str:
        return self._to(address_of(name), "Details", _e(name))

    def _offer(self, name: str, total: Mapping[str, Any] | None) -> str:
        """@relation(REV-086, scope=function)"""
        state = self._t("Not activated")
        if total and (total["reviews"] or total["dollars"]):
            state += f'. {self._t("Reviews")}: {self._number(total["reviews"])}, {self._t("Cost in total")}: {self._dollars(total["dollars"])}'
        return self._item(marks.OFFERED, _e(name), f'<p class="quiet">{state}</p>', self._activate(name) + self._details(name))

    def _search(self) -> str:
        """How old the list is, and the button for a new one. @relation(REV-085, scope=function)"""
        if not self._control.possible:
            return ""
        found = self._control.found()
        text = self._t("Repositories in which you install the GitHub App appear here by themselves.")
        age = self._t("Last update of the list: {}.", self._time(found.at)) if found.at else ""
        button = (f'<span>{self._t("The service asks GitHub for the list.")}</span>' if self._control.is_searching
                  else self._button("search", "Update the list"))
        error = (f'<p class="warn">⚠ {self._t("The list could not be updated: {}", found.error)}</p>' if found.error else "")
        return (f'<p class="quiet">{text}</p>{error}<form class="switch" method="post" action="/repositories">'
                f'<span class="quiet">{age}</span>{button}</form>')

    def _activate(self, name: str) -> str:
        """The buttons for one that is not active. @relation(REV-086, scope=function)"""
        if not self._control.possible:
            return ""
        return (f'<form class="switch" method="post" action="{address_of(name)}">'
                f'{self._button("activate", "Activate, write to GitHub", about=_e(name))}'
                f'{self._button("quiet", "Activate quietly", about=_e(name))}</form>')

    def _pause(self, name: str, more: str = "") -> str:
        """@relation(REV-049, scope=function)"""
        if not self._control.possible:
            return ""
        end = self._control.paused_since(name) is not None
        button = self._button("end", "End the pause", about=_e(name)) if end else self._button("pause", "Pause", about=_e(name))
        return f'<form class="switch" method="post" action="{address_of(name)}">{button}{more}</form>'

    def _figures(self, row: Mapping[str, Any] | None) -> list[tuple[str, str]]:
        """Name and value of what ``Store.totals`` knows about a repository."""
        reviews, pulls, recent, dollars = (row[key] if row else 0 for key in ("reviews", "pulls", "recent", "dollars"))
        return [("Reviews", self._number(reviews)), ("Pull requests", self._number(pulls)),
                (self._t("Cost, last {} days", DAYS), self._dollars(recent)), ("Cost in total", self._dollars(dollars))]

    def repository(self, name: str, before: int | None) -> str:
        """@relation(REV-048, REV-049, REV-086, scope=function)"""
        active = name in self._repositories.active()
        crumb = f'<p><a href="/repositories">{self._t("Repositories")}</a></p>'
        github = self._to(f"{self._settings.url}/{quote(name)}", "Open on GitHub")
        parts = [_head(_e(name), (self._switch(name, github) if active else self._inactive(name, github)) if before is None else "", crumb)]
        if before is None:
            figures = self._facts(self._figures(self._store.totals(limits.first_day(self._now)).get(name)))
            if active:
                whole = self._section("whole", "Whole repository", self._whole(name))
                setup = self._section("setup", "Settings of the repository", self._setup(name))
                parts.append(f'<div class="panel">{whole}<div class="stack wide-gap">{self._section("figures", "So far", figures)}{setup}</div></div>')
            else:
                parts.append(f'<div class="panel">{self._section("figures", "So far", figures)}</div>')
            parts.append(self._section("commands", "Commands", self._commands(name)))
        parts.append(self._section("reviews", "Reviews" if before is None else "Older reviews", self._reviews(before, address_of(name), name)))
        # In a browser without scripts, only loading it again can show what the service has done.
        # An offer changes nothing by itself, and loading it again would undo what somebody is just choosing.
        job = self._store.open_whole(name)
        busy = before is None and (job and job.state != "offered" or self._control.order(name))
        soon = before is None and active and self._control.possible and (
            self._control.order(name) or self._control.setup(name) is None and job is None)
        return self.html(_e(name), "".join(parts), refresh=5 if soon else 60 if busy else 0, tab="/repositories")

    def _inactive(self, name: str, github: str) -> str:
        """@relation(REV-086, scope=function)"""
        text = self._t("The service does nothing here. Once you activate the repository, it reviews new pull requests within "
                       "your limits, obeys commands and writes both into the pull requests. If {} is missing, it opens a "
                       "pull request for it. Pull requests that are open already are only reviewed after a command.",
                       REPO_FILE)
        about = f'<p class="quiet measure">{text}</p>' if self._control.possible else ""
        return f'<p>{self._state(name)}</p>{about}<div class="row">{self._activate(name)}{github}</div>'

    def _setup(self, name: str) -> str:
        """@relation(REV-087, REV-136, scope=function)"""
        setup = self._control.setup(name)
        if setup is None:
            return f'<p class="quiet">{self._t("The service looks for {} in a moment.", REPO_FILE)}</p>'
        if setup.exists:
            file = setup.file or REPO_FILE
            address = f"{self._settings.url}/{quote(name)}/blob/HEAD/{file}"
            text = self._t("This repository has two settings files. Only {} counts, and {} has no effect.", file, setup.overruled)
            return (f'<p><a {_out(address)}>{self._t("{} exists.", file)}</a></p>'
                    + (f'<p class="warn">⚠ {text}</p>' if setup.overruled else "") + (self._unknown(setup.unknown, _UNKNOWN) if setup.unknown else ""))
        if setup.pull.startswith("https://"):
            return (f'<p>{self._t("The service has opened a pull request that adds {}:", REPO_FILE)} '
                    f'<a {_out(setup.pull)}>{_e(setup.pull)}</a></p>')
        refused = (f'<p class="quiet">{self._t("The service could not open a pull request for it: {}", setup.refused)}</p>'
                   if setup.refused else "")
        branch = (self._control.found().branches or {}).get(name, "HEAD")
        return (f'<p>{self._t("There is no {}, so the defaults hold.", REPO_FILE)}</p>{refused}'
                f'<p>{self._to(starter.link(self._settings.url, name, branch), "Create the file on GitHub")}</p>'
                f'<details><summary>{self._t("Content to copy")}</summary>'
                f'<div class="wide"><pre>{_e(starter.TEXT)}</pre></div></details>')

    def _unknown(self, entries: Sequence[Unknown], text: str) -> str:
        """@relation(REV-136, scope=function)"""
        items = "".join(f"<li>{self._t('Line {}', entry.line)}: <code>{_e(entry.name)}</code></li>" for entry in entries)
        more = (f"<p>{self._t("As long as there is an unknown entry under approve, only a person approves pull requests here.")}</p>"
                if approval_unclear(entries) else "")
        return f'<p class="warn">⚠ {self._t(text)}</p><ul class="bullets">{items}</ul>{more}'

    def _button(self, value: str, text: str, main: bool = False, about: str = "") -> str:
        """``about`` is escaped already and tells buttons with the same text apart."""
        label = f' aria-label="{self._t(text)}: {about}"' if about else ""
        return f'<button name="action" value="{value}"{label}{' class="main"' if main else ""}>{self._t(text)}</button>'

    def _whole(self, name: str) -> str:
        """@relation(REV-052, REV-120, scope=function)"""
        if not self._control.possible:
            return self._none("None.")
        if order := self._control.order(name):
            return "<p>" + self._t("The service counts the files. The estimate appears here in a moment."
                                   if order in ("standard", "deep", "continue") else "The service has not taken the order yet.") + "</p>"
        form = f'<form class="switch" method="post" action="{address_of(name)}">{{}}</form>'
        job = self._store.open_whole(name)
        if job is None:
            text = self._t("Reviews all files as they are now. First you see what it will probably cost, and it only "
                           "starts when you confirm that.") + " " + self._t(
                "The result also becomes an issue on GitHub. What could be a security hole is not in it, but in a private "
                "draft of a security advisory, or only here if GitHub does not allow one."
                if self._repositories.publishes(name) else
                "The result only stands here, because the service writes nothing on GitHub for this repository.")
            return (f'<p class="quiet">{text}</p>'
                    + form.format(self._button("standard", "Standard") + self._button("deep", "Deep"))
                    + self._rest(name, form) + self._last(name))
        count = self._store.parts(job)
        if job.state == "offered":
            facts = self._t("{} lines in {} parts, commit {}, {}", self._number(count["lines"] or 0), count["total"],
                            job.head[:12], "Deep" if job.deep else "Standard")
            if finished := self._store.parts_of_all(job)[0]:
                facts += ". " + self._t("{} parts are finished already and cost nothing again.", finished)
            text = self._t("It uses the same limits as the reviews of pull requests. If they are used up, it waits "
                           "between two parts and goes on by itself. Reviews of pull requests come first, but then also "
                           "have to wait for the limits.")
            half = self._t("or {} with the Batch API", self._dollars(job.estimate * BATCH_SHARE))
            return (f'<p><span class="number">{self._t("About {}", self._dollars(job.estimate))}</span> {half}</p>'
                    f'<p>{facts}</p><form class="stack" method="post" action="{address_of(name)}">{self._start_whole(job)}</form>'
                    f'<p class="quiet small">{text}</p>{self._limits()}')
        when = f" {self._t('from {}', self._time(job.ready_at))}" if job.state == "waiting" else ""
        result = self._store.whole_result(job)
        state = self._t(job.state) + when
        if job.state == "waiting" and not (job.reason or job.model) and job.ready_at > self._now:
            state = self._t("Starts at {}", self._time(job.ready_at))
        if result["batch"] and job.state != "batch":
            state += f", {self._t('with the Batch API')}"
        if result["finish_by"]:
            state += f", {self._t('finished by about {}', self._time(result['finish_by']))}"
        reason = f": {_e(plain(job.reason))}" if job.reason else ""
        buttons = [] if result["ended"] else [self._button(f"stop-{job.id}", "Stop")]
        if job.model:  # otherwise nothing has begun, and both would do the same
            buttons += [self._button(f"abort-{job.id}", "Stop at once"), self._about_stopping()]
        stop = form.format("".join(buttons)) if count["open"] else ""
        return f'<p class="first">{state}{reason}</p><p>{self._so_far(job)}</p>{self._parts(job)}{stop}'

    def _about_stopping(self) -> str:
        """Shows itself under the mouse and with the keyboard focus, which a touch also gives. @relation(REV-076, scope=function)"""
        rows = [("Stop", ("No new part begins. Parts that have begun are still finished, which goes on to cost money and can "
                          "take hours with the Batch API.")),
                ("Stop at once", ("Parts that have begun are given up, too. What they have cost is lost. Waiting batches are "
                                  "taken back and only cost something if the model is already working on them."))]
        text = "".join(f"<span><strong>{self._t(name)}:</strong> {self._t(what)}</span>" for name, what in rows)
        return (f'<span class="info" tabindex="0" role="button" aria-label="{self._t("What is the difference?")}" '
                f'aria-describedby="about-stopping">{marks.INFO}<span class="tip" role="tooltip" id="about-stopping">{text}'
                f'<span>{self._t("Finished parts become the result either way.")}</span></span></span>')

    def _start_whole(self, job: Job) -> str:
        """The Enter key presses the first button. That one does nothing outside of a dialog, so only a button that
        somebody chooses starts something.

        @relation(REV-073, REV-074, REV-075, scope=function)
        """
        return ('<button formmethod="dialog" hidden></button><label class="choice"><input type="checkbox" name="batch" value="on">'
                f'{self._t("Use the Batch API: half the price, but it takes many hours")}</label>'
                f'<div class="only-batch"><label class="choice">{self._t("Finished by about (optional)")}'
                '<input type="time" name="by"></label><p class="quiet small">'
                + self._t("If batches would take too long for this time, the rest goes on without them. That costs more, at "
                          "most about as much as without the Batch API. The limits still hold.") + '</p></div>'
                f'<div class="switch">{self._button(f"start-{job.id}", "Start", main=True)}'
                f'{self._button(f"stop-{job.id}", "Do not start")}</div>'
                f'<details><summary>{self._t("Start scheduled")}</summary><div class="switch">'
                f'<input type="time" name="at" value="{self._settings.whole_start}" required '
                f'aria-label="{self._t("Start scheduled")}">'
                f'{self._button(f"later-{job.id}", "Start at this time")}</div>'
                f'<p class="quiet small">{self._t("The review starts when this time comes next, and reviews the commit named above.")}'
                '</p></details>')

    def _rest(self, name: str, form: str) -> str:
        """@relation(REV-103, scope=function)"""
        job = self._store.unfinished_whole(name)
        if job is None:
            return ""
        done, total = self._store.parts_of_all(job)
        text = self._t("The last review ended after {} of {} parts. Continue only reviews the other {}, in the same commit {}, "
                       "and adds them to the result. Here, too, you first see what it will probably cost.",
                       done, total, total - done, job.head[:12])
        return f'{marks.parts(done, total)}<p class="quiet">{text}</p>{form.format(self._button("continue", "Continue"))}'

    def _last(self, name: str) -> str:
        job: Job | None = self._store.latest_job(name, 0)
        if job is None:
            return ""
        reason = f": {_e(plain(job.reason))}" if job.reason else ""
        return (f'<p>{self._t("Last time:")} <a href="/jobs/{job.id}">{self._time(job.created)}</a>, '
                f'{self._t(job.state)}{reason}</p>')

    def _switch(self, name: str, github: str) -> str:
        """@relation(REV-049, REV-086, scope=function)"""
        publishes = self._repositories.publishes(name)
        results = f'<span class="quiet">{self._results(name)}</span>' if publishes else ""
        state = f'<p class="row">{self._state(name)}{results}</p>'
        if not self._control.possible:
            text = self._t("Pausing is not possible, because the web page cannot write to the volume control. See the installation guide.")
            return f'{state}<p class="quiet">{text}</p><div class="row">{github}</div>'
        more = "" if self._repositories.is_fixed(name) else self._button("deactivate", "Deactivate")
        texts = []
        if self._control.paused_since(name) is not None:
            texts += ["Nothing new is reviewed here.", *(["New pull requests and commands get a comment that says so."] if publishes else []),
                      "When the pause ends, the reviews that were left out in open pull requests start by themselves."]
        if not publishes:
            texts.append("Results only stand on this page, nothing is written on GitHub.")
        about = f'<p class="quiet measure">{" ".join(map(self._t, texts))}</p>' if texts else ""
        return f'{state}{about}<div class="row">{self._pause(name, more)}{github}</div>'

    def _commands(self, name: str) -> str:
        groups: dict[tuple[str, str], tuple[set[int], dict[str, tuple[int, float]]]] = {}
        for run in self._store.runs(name):
            runs, models = groups.setdefault((run.command, run.author), (set(), {}))
            runs.add(run.number)
            if run.model:
                count, dollars = models.get(run.model, (0, 0.0))
                models[run.model] = count + 1, dollars + run.dollars
        if not groups:
            return self._none("Nothing has run yet.")
        known = {"": self._t("automatic review"), "whole": self._t("whole repository"),
                 "whole deep": self._t("whole repository, deep")}
        rows = []
        for (command, author), (runs, models) in sorted(
                groups.items(), key=lambda group: (-sum(cost for _, cost in group[1][1].values()), group[0])):
            who = (self._t(author) if author == WEB_PAGE else _e(author)) or self._t("ClawDigger" if not command else "web page" if command in known else "not recorded")
            used = [f'<span class="line">{_e(model)}: {self._number(count)} ×, {self._dollars(cost)}</span>'
                    for model, (count, cost) in sorted(models.items(), key=lambda item: -item[1][1])]
            rows.append([known.get(command) or f"<code>{_e(command)}</code>", who,
                         self._number(len(runs)), "<br>".join(used) or self._t("none"),
                         self._dollars(sum(cost for _, cost in models.values()))])
        return self._table(("Command", "Started by", "Times", "Models", "Cost"), rows, right=(2, 4))

    # One review ----------------------------------------------------------

    def job(self, number: int, show: str = "") -> str | None:
        """``show``: only findings of this severity, or ``CLEAN_CODE``. @relation(REV-040, scope=function)"""
        job = self._store.job(number)
        if job is None:
            return None
        where = f"{self._settings.url}/{quote(job.repository)}"
        name = self._name(job.repository, job.number) if job.number else self._t("{}, whole repository", job.repository)
        crumb = f'<p><a href="/">{self._t("Overview")}</a> <span class="quiet">/ {name}</span></p>'
        title = _e(job.title) if job.number else name
        link = self._to(f"{where}/pull/{job.number}", "Open on GitHub", main=True) if job.number else self._to(
            address_of(job.repository), "Open the repository")
        review = self._store.review(number)
        if review is None:
            state = self._waits(job) if job.state in ("waiting", "batch") else self._state_of(job.state, job.reason)
            begun = self._steps(job) if job.state in ("running", "batch") and job.number else self._parts(job) if not job.number else ""
            body = _head(title, f"<p>{state}</p>", crumb) + (f'<div class="stack">{begun}</div>' if begun else "") + f'<div class="row">{self._start(job)}{link}</div>'
            return self.html(name, body, refresh=60 if job.state in ("waiting", "running", "batch") else 0, tab="/")
        data = json.loads(review["data"])
        findings = data["findings"]
        facts = self._t("{} lines, reviewed: {}", self._number(review["lines"]), self._time(review["at"]))
        blob = f"{where}/blob/{quote(job.head)}"
        verdict = self._verdict(data["verdict"])
        if count := sum(found["kind"] == "defect" and found["severity"] in BLOCKING for found in findings):
            verdict += f'<span class="quiet">{self._t("{} of {} findings", count, sum(found["kind"] == "defect" for found in findings))}</span>'
        about = "" if job.number else self._on_github(job, where)
        body = (_head(title, f'<p class="quiet">{name}, {facts}</p>', crumb)
                + f'<div class="stack"><p class="result{" stop" if data["verdict"] != "clear" else ""}">{verdict}</p>{about}<div class="row">{link}</div></div>'
                + f'<div class="cols"><div class="stack wide-gap">{self._findings(job, findings, show, blob)}{self._settled(data, blob)}'
                + f'{self._material(data, blob)}</div><div class="rail">{self._guide(job)}{self._cost_of(job, review, data)}'
                + self._section("analysers", "Static analysers", self._analysers(data["reports"])) + "</div></div>")
        return self.html(name, body, tab="/")

    def _findings(self, job: Job, findings: Sequence[dict[str, Any]], show: str, blob: str) -> str:
        """The heaviest first. The filters are links, so they work without scripts. @relation(REV-953, scope=function)"""
        kinds = [*reversed(marks.LAYERS), CLEAN_CODE]
        sorted_ = sorted(findings, key=lambda found: kinds.index(_kind(found)) if _kind(found) in kinds else len(kinds))
        counts = Counter(map(_kind, findings))
        if show not in counts:
            show = ""
        chosen = [self._finding(found, blob, not job.number and confidential(found))
                  for found in sorted_ if show in ("", _kind(found))]
        filters = [("", "All", len(findings)), *((kind, _KINDS[kind], counts[kind]) for kind in kinds if counts[kind])]
        links = "".join(
            f'<a href="/jobs/{job.id}{f"?show={kind}" if kind else ""}#findings"{" aria-current=\"true\"" if kind == show else ""}>'
            f'{self._t(text)} <span class="quiet">{count}</span></a>' for kind, text, count in filters)
        menu = f'<nav class="chips" aria-label="{self._t("Show findings")}">{links}</nav>' if len(filters) > 2 else ""
        about = self._t("Critical, high and medium findings block. Low ones and remarks on clean code do not.")
        return self._section("findings", "Findings", f'{menu}<p class="quiet small">{about}</p><div>{"".join(chosen)}</div>' if findings
                             else self._none("None."))

    def _settled(self, data: Mapping[str, Any], blob: str) -> str:
        """What is fixed, and what the counter-check has dropped."""
        parts = []
        for key, title, unfolded in (("fixed", "Fixed since the last review", True), ("dropped", "Left out by the counter-check", False)):
            items = "".join(
                f"<li>{self._principle(item['finding'])}{_text(item['finding']['title'])}<br>{self._place(item['finding'], blob)}"
                f'<br><span class="quiet">{_text(item["reason"])}</span></li>' for item in data.get(key, ()))
            if items:
                parts.append(f'<details{" open" if unfolded else ""}><summary>{self._t(title)}: {len(data[key])}</summary>'
                             f'<ul class="settled">{items}</ul></details>')
        return self._section("settled", "Settled", "".join(parts)) if parts else ""

    def _material(self, data: Mapping[str, Any], blob: str) -> str:
        """What the review has looked at besides the findings."""
        parts = []
        if data.get("criteria"):
            parts.append(self._section("criteria", "Criteria of the OpenSSF", self._criteria(data["criteria"])))
        for key, title in (("requirements", "Requirements"), ("left_out", "Not reviewed, too large")):
            if data.get(key):
                parts.append(self._section(key, title, f'<div class="wide"><pre>{_e(chr(10).join(data[key]))}</pre></div>'))
        messages = [message for report in data["reports"] for message in report["messages"]]
        if messages:
            parts.append(self._section("messages", "Messages of the analysers", self._table(("File", "Analyser", "Message"), [
                [self._place(message, blob), f"{_e(message['tool'])}<br>{_e(message['rule'])}", _e(message["text"])]
                for message in messages], bare=(1, 2))))
        return "".join(parts)

    def _guide(self, job: Job) -> str:
        """What the model has written for the pull request, also if it is not there yet. @relation(REV-951, scope=function)"""
        post = self._store.post(job.id)
        guide = json.loads(post["guide"] or "null") if post else None
        if not guide:
            return ""
        parts = "".join(
            f'<li><div><strong>{_text(part["title"])}</strong> <span class="quiet">{_text(part["text"])}</span>'
            f'{"".join(f"<br><code>{_e(path)}</code>" for path in part["files"])}</div></li>' for part in guide["parts"])
        cut = self._texts("The description covers only the first part of this large change.") if guide.get("cut") else ""
        return self._section("guide", "Read in this order", f'<p>{_text(guide["summary"])}</p>'
                             + (f'<p class="quiet small">{_e(cut)}</p>' if cut else "") + (f'<ol class="order">{parts}</ol>' if parts else ""))

    def _cost_of(self, job: Job, review: Mapping[str, Any], data: Mapping[str, Any]) -> str:
        usage = data["usage"]
        facts = [("This review", f"<strong>{self._dollars(review['dollars'])}</strong>"), ("Model", _e(review["model"])),
                 ("Input tokens", self._number(usage["input"] + usage["cache_write"] + usage["cache_read"])),
                 ("of them cached", self._number(usage["cache_read"])), ("Output tokens", self._number(usage["output"])),
                 ("Commit", f"<code>{_e(job.head[:12])}</code>")]
        if "parts" in data:
            ended = f" ({_e(data['ended'])})" if data.get("ended") else ""
            facts.append(("Parts", self._t("{} of {}", *data["parts"].values()) + ended))
        return self._section("cost", "Cost", self._facts(facts))

    def _on_github(self, job: Job, where: str) -> str:
        """Where the findings of a whole repository stand. @relation(REV-053, scope=function)"""
        post = self._store.post(job.id)
        if post is None:
            return ""
        stands = self._store.whole_result(job)
        links = []
        if stands["issue"]:
            links.append(f'<a {_out(f"{where}/issues/{stands["issue"]}")}>{self._t("Issue {}", stands["issue"])}</a>')
        for one in (*self._store.continued(job), job):
            if (draft := self._store.whole_result(one)["advisory"]).startswith("https://"):
                links.append(f'<a {_out(draft)}>{self._t("Draft of a security advisory")}</a>')
        if post["state"] == "waiting":
            links.append(self._t("is being written") + (f": {_e(post['reason'])}" if post["reason"] else ""))
        elif post["state"] != "done":
            links.append(f"{self._t('could not be written')}: {_e(post['reason'])}")
        refused = f"<p>{self._t('Confidential findings only stand here: {}', stands['refused'])}</p>" if stands["refused"] else ""
        return f"<p>{self._t('On GitHub')}: {', '.join(links)}</p>{refused}"

    def _facts(self, facts: Iterable[tuple[str, str]]) -> str:
        return '<dl class="facts">' + "".join(f"<dt>{self._t(name)}</dt><dd>{value}</dd>" for name, value in facts) + "</dl>"

    def _place(self, found: dict[str, Any], blob: str) -> str:
        path = found["path"].encode("utf-8", "surrogateescape")
        if not found["line"]:  # the whole file, which may be gone
            return f"<code>{_e(found["path"])}</code>"
        return (f'<a {_out(f"{blob}/{quote(path)}#L{int(found["line"])}")}><code>'
                f'{_e(found["path"])}:{int(found["line"])}</code></a>')

    def _criteria(self, criteria: list[dict[str, Any]]) -> str:
        """@relation(REV-135, scope=function)"""
        t = self._texts
        rows = []
        for one in criteria:
            first, others = first_files(one["files"])
            files = ", ".join([*first, *([t("{} more", others)] if others else [])])
            note = f"{t(NOTES[one['note']]) if one['note'] else ''} {files}".strip()
            rows.append([_e(t(NAMES[one["name"]])), _e(t(STATES[one["state"]])), _e(note)])
        return self._table(("Criterion", "State", "Note"), rows, bare=(1, 2))

    def _principle(self, found: dict[str, Any]) -> str:
        """Start of the title of a clean code remark, with a link to the explanation."""
        name = principle(found["kind"], found["rule"])
        return f'<a {_out(principle_page(name, self.language == "de"))}>{name}</a>: ' if name else ""

    def _finding(self, found: dict[str, Any], blob: str, secret: bool = False) -> str:
        """Red only says that it blocks. The severity stands there in words. @relation(REV-953, scope=function)"""
        if found["kind"] == "defect":
            level = f'<p class="level{" stop" if found["severity"] in BLOCKING else ""}">{marks.layers(found["severity"])}<span class="first">{self._t(found["severity"])}</span></p>'
        else:
            level = f'<p class="level">{self._t("Clean code")}</p>'
        rule = f' <span class="quiet small">{_e(found["rule"])}</span>' if found["rule"] else ""
        if secret:
            rule += f' <span class="quiet small">({self._t("confidential")})</span>'
        source = (f'<p class="quiet small">{self._t("First reported by {}.", found["analyser"])}</p>'
                  if found["analyser"] else "")
        if found.get("origin"):
            source += f'<p class="quiet small">{self._t("Stands since job {}.", found["origin"]["job"])}</p>'
        return (f'<article class="finding">{level}<div><h3>{self._principle(found)}{_text(found["title"])}</h3>'
                f'<p>{self._place(found, blob)}{rule}</p><p class="text">{_text(found["text"])}</p>{source}</div></article>')

    def _analysers(self, reports: list[dict[str, Any]]) -> str:
        if not reports:
            return self._none("None.")
        return self._table(("Analyser", "Files", "Messages"), [
            [_e(report["tool"]) + ("" if report["state"] == "ran" else
                                   f'<br><span class="quiet small">{self._t(report["state"]) if report["state"] in _GERMAN else _e(report["state"])}</span>'),
             self._number(report["files"]), self._number(len(report["messages"]))] for report in reports], right=(1, 2), narrow=True)

    # Access tokens ---------------------------------------------------------

    def tokens(self, error: bool = False) -> str | None:
        """The own ones of the person. Without the volume, the installation has no API. With an error the page does not
        update itself, because the message would vanish then.

        @relation(REV-095, REV-098, scope=function)
        """
        if not self._tokens.possible:
            return None
        title = self._t("Access tokens")
        text = self._t("Programs use the API with them, and language models the MCP server. You only see your own ones.")
        head = _head(title, f'<p class="quiet">{text}</p>{self._alert(error)}')
        if self._creator is None:
            text = self._t("There are only access tokens if the web page has a sign-in. See the installation guide.")
            return self.html(title, f"{head}<p>{text}</p>", tab=TOKENS)
        rows = [self._token(token) for token in self._tokens.of(self._creator)]
        table = (self._table(("Name", "API", "MCP server", "Budget", "Repositories", "Ends", ""), rows) if rows
                 else self._none("None."))
        form = self._token_form(TOKENS, "", Rights(READ, READ, False, None), "create", "Create")
        return self.html(title, head + self._section("own", "Your access tokens", table) + self._section("new", "New access token", form),
                         tab=TOKENS, live=not error)

    def token(self, number: str, error: bool = False) -> str | None:
        """What one token may do, to change it. @relation(REV-098, scope=function)"""
        token = self._tokens.get(number, self._creator) if self._creator else None
        if token is None:
            return None
        title, address = _e(token.name), f"{TOKENS}/{token.id}"
        form = self._token_form(address, token.name, token.rights, "change", "Save",
                                repositories_for(token, self._repositories))
        facts = self._t("Created: {}. Ends: {}.", self._time(token.created), self._time(token.until))
        crumb = f'<p><a href="{TOKENS}">{self._t("Access tokens")}</a></p>'
        revoke = (f'<form class="switch" method="post" action="{address}">{self._button("revoke", "Revoke")}<span class="quiet">'
                  f'{self._t("The token ends at once. This cannot be undone.")}</span></form>')
        body = (_head(title, f'<p class="quiet">{facts}</p>{self._alert(error)}', crumb) + self._section("rights", "Change", form)
                + self._section("end", "Revoke", revoke))
        return self.html(title, body, tab=TOKENS, live=not error)

    def _alert(self, error: bool) -> str:
        if not error:
            return ""
        text = self._t("Give a name, a number of days up to {}, access to the API or the MCP server, a budget up to {} dollars "
                       "and at least one repository.", MAX_DAYS, MAX_BUDGET)
        return f'<p class="alert" role="alert">{text}</p>'

    def _token(self, token: Token) -> list[str]:
        rights, ends = token.rights, _words(self._time(token.until))
        if not is_valid(token, self._settings, self._control, self._now):
            ends += f'<br><span class="warn">{self._t("no longer valid")}</span>'
        seen = self._t("all") if rights.repositories is None else "<br>".join(map(_e, rights.repositories))
        if rights.security:
            seen += f'<br><span class="quiet">{self._t("also confidential findings")}</span>'
        # The name leads there, too, because on a phone the button only comes after scrolling.
        return [f'<a href="{TOKENS}/{token.id}">{_e(token.name)}</a>', _words(self._t(_LEVELS[rights.api])),
                _words(self._t(_LEVELS[rights.mcp])), _words(self._budget(token)), seen, ends,
                self._to(f"{TOKENS}/{token.id}", "Change", _e(token.name))]

    def _budget(self, token: Token) -> str:
        """Also what a token has cost whose budget somebody has taken away. @relation(REV-100, scope=function)"""
        used = spent_this_month(token, self._settings, self._store, self._now)
        if not token.rights.budget and not used:
            return self._t("none")
        return self._t("{} of {} this month", *(self._dollars(value).replace(" ", "\N{NO-BREAK SPACE}")
                                                 for value in (used, token.rights.budget)))

    def _token_form(self, address: str, name: str, rights: Rights, action: str, label: str,
                    repositories: Collection[str] | None = None) -> str:
        """``repositories``: those to choose from, otherwise the active ones."""
        def box(field: str, value: str, text: str, on: bool) -> str:
            return (f'<label class="choice"><input type="checkbox" name="{field}" value="{_e(value)}"{" checked" if on else ""}>'
                    f'{text}</label>')

        def level(field: str, title: str, chosen: str) -> str:
            options = "".join(f'<option value="{value}"{" selected" if value == chosen else ""}>{self._t(text)}</option>'
                              for value, text in _LEVELS.items())
            return f'<label class="field">{self._t(title)}<select name="{field}">{options}</select></label>'

        names = "".join(box("repository", one, _e(one), rights.repositories is not None and one in rights.repositories)
                        for one in (self._repositories.active() if repositories is None else repositories))
        days = "" if action == "change" else (
            f'<label class="field">{self._t("Valid for how many days")}<input name="days" type="number" min="1" '
            f'max="{MAX_DAYS}" value="{TOKEN_DAYS}" required></label>')
        write = self._t("With read and write, a token can pause repositories, estimate the review of a whole repository and "
                        "stop it. Everything that costs money also needs a budget.")
        spend = self._t("With a budget, a token can start reviews, end pauses and activate repositories. Only the reviews that "
                        "it starts itself count for the budget. The limits of the server hold as well. 0: it cannot start any.")
        secret = self._t("Without this, a token only learns that there are findings that could be security holes. A language "
                         "model that reads them sends them to its provider.")
        return (f'<form class="token" method="post" action="{address}">'
                f'<label class="field">{self._t("Name")}<input name="name" value="{_e(name)}" maxlength="{MAX_NAME}" '
                f'autocomplete="off" required></label>{days}'
                f'<div class="pair">{level("api", "API", rights.api)}{level("mcp", "MCP server", rights.mcp)}</div>'
                f'<p class="quiet">{write}</p><label class="field">{self._t("Budget per month in dollars")}<input name="budget" '
                f'type="number" min="0" max="{MAX_BUDGET}" step="0.01" value="{rights.budget:g}" required></label>'
                f'<p class="quiet">{spend}</p><fieldset><legend>{self._t("Repositories")}</legend>'
                f'{box("all", "on", self._t("All repositories, also later ones"), rights.repositories is None)}'
                f'<div class="only-some">{names}</div></fieldset>'
                f'{box("security", "on", self._t("May also read confidential findings"), rights.security)}'
                f'<p class="quiet">{secret}</p><div>{self._button(action, label, main=True)}</div></form>')

    def created_token(self, token: Token, secret: str) -> str:
        """The only page that ever shows the token. It does not update itself, because the token would vanish then.

        @relation(REV-102, scope=function)
        """
        title = self._t("New access token")
        rights = token.rights
        facts = self._facts((("API", self._t(_LEVELS[rights.api])), ("MCP server", self._t(_LEVELS[rights.mcp])),
                             ("Budget", self._budget(token)), ("Ends", self._time(token.until))))
        return self.html(title, (
            f'{_head(title)}<section class="panel new-token"><h2>{_e(token.name)}</h2>'
            f'<p id="once">{self._t("Copy the token now. Nobody can see it again later.")}</p>'
            f'<div class="copying"><code class="secret" aria-describedby="once">{_e(secret)}</code>'
            f'<button type="button" class="copy" aria-live="polite" data-done="✓ {self._t("Copied")}" '
            f'data-failed="{self._t("Please copy it by hand")}" hidden>{self._t("Copy")}</button></div>'
            f'{facts}</section><p>{self._to(TOKENS, "Back to the access tokens")}</p>'
            '<script src="/copy.js" defer></script>'), tab=TOKENS, live=False)

    # Cost ----------------------------------------------------------------

    def consumption(self, by: str = "") -> str:
        """``by``: whether the bars stand for models instead of repositories. @relation(REV-040, scope=function)"""
        today = datetime.fromtimestamp(self._now).date()
        days = [today - timedelta(days=back) for back in range(DAYS - 1, -1, -1)]
        per_day: dict[date, float] = dict.fromkeys(days, 0.0)
        groups: dict[tuple[str, str], list[float]] = {}
        for row in self._store.spending(self._now - (DAYS + 1) * 24 * 3600):
            day = datetime.fromtimestamp(row["at"]).date()
            if day not in per_day:
                continue
            per_day[day] += row["dollars"]
            group = groups.setdefault((row["repository"], row["model"]), [0.0, 0.0, 0.0])
            for place, value in enumerate((row["read"], row["output"], row["dollars"])):
                group[place] += value
        month = next(window for window in limits.windows(self._settings.limits, self._store.spent(), self._now) if window.name == "month")
        facts = self._t("{} to {}. In this month, {} of {} are used.", self._day(days[0]), self._day(today), self._dollars(month.used),
                        self._dollars(month.limit))
        body = _head(self._whereto(groups, sum(per_day.values())), f'<p class="quiet">{facts}</p>')
        if any(per_day.values()):
            most = max(per_day, key=per_day.__getitem__)
            text = self._t("Most on {}: {}.", self._day(most), self._dollars(per_day[most]))
            used = [[self._day(day), self._dollars(dollars)] for day, dollars in reversed(per_day.items()) if dollars]
            body += self._section("days", "Per day", (
                f'{self._chart(per_day)}<p class="quiet small">{text}</p><details><summary>{self._t("All days as a table")}</summary>'
                f'{self._table(("Day", "Cost"), used, right=(1,), narrow=True)}</details>'))
            by = by if by == "model" else ""
            choices = "".join(f'<a href="/consumption{address}"{" aria-current=\"true\"" if chosen else ""}>{self._t(name)}</a>'
                              for address, name, chosen in (("#shares", "By repository", not by), ("?by=model#shares", "By model", bool(by))))
            body += self._section("shares", "Where it goes", self._shares(groups, bool(by)),
                                  f'<nav class="seg" aria-label="{self._t("Group the cost")}">{choices}</nav>')
        if groups:
            rows = [[_e(repository), _e(model), self._number(read), self._number(output), self._dollars(dollars)]
                    for (repository, model), (read, output, dollars) in sorted(groups.items(), key=lambda g: -g[1][2])]
            rows.append([self._t("Total"), "", *(self._number(sum(g[n] for g in groups.values())) for n in (0, 1)),
                         self._dollars(sum(per_day.values()))])
            body += self._section("numbers", "All numbers", self._table(
                ("Repository", "Model", "Input tokens", "Output tokens", "Cost"), rows, right=(2, 3, 4), bare=(1,), total=True))
        return self.html(self._t("Cost"), body, tab="/consumption")

    def _whereto(self, groups: Mapping[tuple[str, str], Sequence[float]], total: float) -> str:
        """The result in one sentence."""
        if not total:
            return self._t("No cost in the last {} days", DAYS)
        sums = Counter[str]()
        for (repository, _), (*_, dollars) in groups.items():
            sums[repository] += dollars
        (largest, dollars), = sums.most_common(1)
        if len(+sums) == 1:
            return self._t("{} in {} days, all of it for {}", self._dollars(total), DAYS, largest)
        return self._t("{} in {} days, {}\N{NO-BREAK SPACE}% of it for {}", self._dollars(total), DAYS, self._number(100 * dollars / total), largest)

    def _day(self, day: date) -> str:
        return f"{day:%d.%m.}" if self.language == "de" else f"{day:%b} {day.day}"

    def _chart(self, per_day: dict[date, float]) -> str:
        """All places are percentages, so the diagram fits every width without smaller letters."""
        step = _step(max(per_day.values()))
        high = step
        while high < max(per_day.values()):
            high += step
        slot, scale, axis, lines, bars = 100 / len(per_day), 100 / high, "", "", ""
        for line in range(round(high / step) + 1):
            y = 100 - line * step * scale
            axis += f'<text x="100%" y="{y:.1f}%" dy=".35em" text-anchor="end">{self._dollars(line * step)}</text>'
            lines += f'<line class="grid" x2="100%" y1="{y:.1f}%" y2="{y:.1f}%"/>'
        last = len(per_day) - 1
        for number, (day, dollars) in enumerate(per_day.items()):
            tall = max(dollars * scale, 0.5)  # even the smallest one stays visible
            bar = (f'<rect class="bar" x="{number * slot + 0.15:.2f}%" y="{100 - tall:.2f}%" width="{slot - 0.3:.2f}%" '
                   f'height="{tall:.2f}%"/>') if dollars else ""
            bars += (f'<g><rect class="hit" x="{number * slot:.2f}%" width="{slot:.2f}%" height="100%"/>{bar}'
                     f"<title>{self._day(day)}: {self._dollars(dollars)}</title></g>")
            if (last - number) % 7 == 0:
                place = ('x="100%" text-anchor="end"' if number == last else f'x="{(number + .5) * slot:.2f}%" text-anchor="middle"')
                bars += f'<text {place} y="100%" dy="1.6em">{self._day(day)}</text>'
        label = self._t("Cost per day, last {} days", DAYS)
        return f'<div class="chart" role="img" aria-label="{label}"><svg class="axis">{axis}</svg><svg class="plot">{lines}{bars}</svg></div>'

    def _shares(self, groups: dict[tuple[str, str], list[float]], by_model: bool) -> str:
        """One bar per repository, divided by model, or one per model. The table below has the same numbers."""
        models: dict[str, float] = {}
        for (_, model), (*_, dollars) in groups.items():
            models[model] = models.get(model, 0.0) + dollars
        # More colours would be hard to tell apart. In the order of their names, the colours stay when the same
        # models change places by cost. They can only change when a model joins or leaves the named ones.
        paid = sorted((model for model in models if models[model] > 0), key=lambda model: -models[model])
        named = sorted(paid[:COLOURS], reverse=True)
        names = [*named, self._t("Other models")] if len(paid) > COLOURS else named
        bars: dict[str, list[float]] = {}
        for (repository, model), (*_, dollars) in groups.items():
            if dollars > 0:
                bar = bars.setdefault(model if by_model else repository, [0.0] * len(names))
                bar[named.index(model) if model in named else COLOURS] += dollars
        scale = 100 / max(map(sum, bars.values()))
        items = []
        for name, bar in sorted(bars.items(), key=lambda b: -sum(b[1])):
            x, marks_ = 0.0, ""
            for place, dollars in enumerate(bar):
                if dollars:
                    wide = max(dollars * scale, 0.5)
                    marks_ += f'<rect class="part model-{place}" x="{x:.2f}%" width="{wide:.2f}%" height="100%"/>'
                    x += wide
            told = [f"{name}: {self._dollars(sum(bar))}"]
            if not by_model:
                told += [f"{model}: {self._dollars(dollars)}" for model, dollars in zip(names, bar, strict=True) if dollars]
            items.append(f'<li><span class="of">{_e(name)}</span><svg aria-hidden="true">{marks_}<title>{_e(chr(10).join(told))}</title></svg>'
                         f'<span class="right">{self._dollars(sum(bar))}</span></li>')
        legend = "".join(f'<span><i class="key model-{place}"></i>{_e(name)}</span>' for place, name in enumerate(names))
        shown = f'<p class="legend small">{legend}</p>' if len(names) > 1 and not by_model else ""
        return f'{shown}<ul class="bars">{"".join(items)}</ul>'


def _head(title: str, below: str = "", above: str = "") -> str:
    """The top of a page. Everything is HTML already."""
    return f'<div class="head">{above}<h1>{title}</h1>{below}</div>'


def _kind(found: Mapping[str, Any]) -> str:
    """The severity of a finding, or ``CLEAN_CODE``."""
    return found["severity"] if found["kind"] == "defect" else CLEAN_CODE


def _words(text: str) -> str:
    """Breaks a narrow cell of a table only between words. ``text`` is escaped already."""
    return " ".join(f'<span class="line">{word}</span>' for word in text.split(" "))


def repositories_for(token: Token, repositories: Repositories) -> tuple[str, ...]:
    """Those to choose from when somebody changes a token. It may keep one that is no longer active."""
    return tuple(dict.fromkeys((*repositories.active(), *(token.rights.repositories or ()))))


def address_of(repository: str) -> str:
    """The page of a repository. The settings only allow names without special characters."""
    return f"/repositories/{quote(repository)}"


def _next(clock_time: str, now: float) -> float:
    """When it is this time next, in the time zone of the page."""
    hour, minute = map(int, clock_time.split(":"))
    today = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    at = today.timestamp()
    return at if at > now else (today + timedelta(days=1)).timestamp()


def order_of(body: bytes, now: float) -> str:
    """What a form of a repository asks for, as the service reads it, or nothing if it is not one of these forms.

    @relation(REV-052, REV-073, REV-074, REV-075, scope=function)
    """
    pairs = parse_qsl(body.decode("ascii", "replace"), keep_blank_values=True)
    fields = dict(pairs)
    action = fields.pop("action", "")
    if action in ("pause", "end", "standard", "deep", "continue", "activate", "quiet", "deactivate") and len(pairs) == 1:
        return action
    match = re.fullmatch(r"(start|later|stop|abort)-([0-9]{1,15})", action)
    if match is None or len(fields) + 1 != len(pairs) or not fields.keys() <= {"batch", "at", "by"}:
        return ""
    if match[1] in ("stop", "abort"):
        return f"{match[1]} {match[2]}"
    order, start = f"start {match[2]}", now
    batch, by = fields.get("batch") == "on", fields.get("by", "")
    if any(value and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value) for value in (fields.get("at"), by)):
        return ""
    if match[1] == "later":
        if not fields.get("at"):
            return ""
        start = _next(fields["at"], now)
        order += f" {start:.0f}"
    # Without the check mark, the page does not show the second time.
    return order + (" batch" if batch else "") + (f" by={_next(by, start):.0f}" if batch and by else "")


def _step(high: float) -> float:
    """A round distance between the lines, so that there are at most five."""
    step = 0.1
    for factor in (2, 2.5, 2) * 5:
        if high <= 5 * step:
            break
        step *= factor
    return step


def _e(text: str) -> str:
    return escape(text, quote=True)


def _out(address: str) -> str:
    """Attributes of a link that leaves the web page, for example to GitHub. @relation(REV-104, scope=function)"""
    return f'href="{_e(address)}" target="_blank" rel="noopener"'


def _text(text: str) -> str:
    """Text of the model. Only `code` gets a form of its own."""
    return re.sub(r"`([^`\n]+)`", r"<code>\1</code>", _e(text))


def is_german(header: str) -> bool:
    """Whether the browser wants German before English."""
    weights: dict[str, float] = {}
    for part in header.lower().split(","):
        name, _, weight = part.partition(";")
        match = re.fullmatch(r"q=([01](?:\.[0-9]{0,3})?)", "".join(weight.split()))
        # Without a weight it is 1. The first of equal ones wins, so a later one must be larger.
        value = float(match[1]) if match else 1.0
        language = re.split(r"[-_]", name.strip())[0]
        if language in ("de", "en") and value > weights.get(language, 0):
            weights.pop(language, None)
            weights[language] = value
    return max(weights, key=weights.__getitem__, default="en") == "de"


def known_host(header: str, names: tuple[str, ...]) -> bool:
    """Another name would let a web page of a stranger read this one (DNS rebinding).

    @relation(REV-050, scope=function)
    """
    host = urlsplit(f"//{header}").hostname or ""
    if host == "localhost" or host in names:
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
