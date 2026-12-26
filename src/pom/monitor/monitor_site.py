"""The MonitorSite: a web page of the recent turns (the last hour, and any the chart still shows), for a person to open from another machine.

Open it on the Printer's network (for example http://pom1.local:8080) and it shows how the Printer is doing and the newest
turns first. Click a turn for its details: the hinge, the exemplars the oracle was shown, the portent it wrote, the
score, the bar it had to beat and the window at that moment. The turns come from a TurnHistory; the Conductor adds to
it and this module only reads.

Design decisions, and why:
  * THE HINGE IS WHAT SOMEONE SAID IN THE ROOM. The page asks for a password (HTTP basic auth, any user name; the password
    is compared in constant time), the site will not start without one, unless `require_password` is false: then it asks nobody, and
    says so in the log when it is built. And `show_attempt_text=False` hides the words of every
    attempt (the hinges, and what was heard in the chart's tooltips) and shows numbers only. Nothing the page shows is stored anywhere but
    memory (the TurnHistory's and the ChartNotebook's). The pages are never
    cached (`Cache-Control: no-store`), so a browser does not keep them.
  * All text is escaped by the template engine (Flask turns on autoescape for these templates), because the hinge and the
    portent are untrusted words. The only script is a few lines inline, and a Content-Security-Policy allows nothing else.
  * The page updates itself: a few lines of script ask `/api/turns` every few seconds, update the numbers in place, and
    reload the page when a newer turn has arrived. There are no websockets. The same feed is a plain JSON document.
  * THE CHART. With a ChartNotebook the page draws the last 30 minutes of scores and the bar above "Turns, newest first" (see
    score_chart), as inline SVG made on the server; the same script refreshes it from `/chart.svg` on each poll. Each dot's tooltip
    is its score and bar, with what was heard above them while `show_attempt_text` is on, and its qualifier dots link to the turn pages.
  * Nothing here may stop the oracle (see pom/__init__.py). A missing password, a port that is taken, or a status function
    that fails is logged (CRITICAL for the first two: the site is not running) and never raises.
    `strict=True` raises MonitorSiteError instead, for tests and dev tools.
  * The server is werkzeug's own, in a thread of its own, one request at a time per connection and several connections at
    once. It is the server Flask ships for development, meant for a single reader on a trusted network behind a password,
    which is what this is. Start and stop are the only places that know about it, so it can be swapped.
  * What the page says about the Printer's state (the bar now, how many attempts were heard, which servers are up) is not
    known here: the caller passes a function that returns a MonitorStatus. Without one the page says only what the history
    knows.
  * THE ONE CONTROL. With an DemoModeSwitch the page has a tile, "demo mode", that turns it on and off: the page's script
    sends `POST /api/demo` with `{"on": true}` or false, behind the same password as every page. Only a JSON request is taken, which
    a form on another site cannot send, so another page in the same browser cannot flip it. Every open page shows the change on its next
    poll. Without a switch there is no tile and no such address. A SilentModeSwitch gets a second tile, "silent mode", the same way, through
    `POST /api/silent`.
  * This module never reads Config; the entry point passes the settings in.
"""
import hmac
import ipaddress
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional

from flask import Flask, Response, abort, jsonify, render_template_string, request
from werkzeug.serving import WSGIRequestHandler, make_server

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.bookkeeper.log_setup import get_logger
from pom.vocabulary import MonitorLight
from pom.defaults import ChartSettings, MonitorSettings
from pom.monitor.score_chart import render_score_chart
from pom.monitor.chart_notebook import ChartNotebook
from pom.monitor.turn_history import TurnHistory, TurnRecord

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module 
_log = get_logger(__name__, DEBUG)


class _PollingRequestHandler(WSGIRequestHandler):
    """werkzeug's request handler, except that the line it prints for every request goes through this module's logger, at DEBUG.

    The page asks `/api/turns` and `/chart.svg` every few seconds for as long as it is open. werkzeug prints a line for each straight
    to the console, whatever the logging settings say, which buries everything else. As a DEBUG line from this module's logger it
    follows the usual rules: hidden at INFO, shown when this module (or the whole project) is at DEBUG. The line holds the path and
    the status, no text of any turn. Problems werkzeug reports itself are not touched.
    """

    def log_request(self, code="-", size="-"):
        _log.debug('%s "%s" %s', self.address_string(), self.requestline, code)

REALM = "Printer of Mysteries"
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'",
}


class MonitorSiteError(ValueError):
    """Raised for any site problem, but only in strict mode (development and tests)."""


@dataclass(frozen=True, slots=True)
class MonitorStatus:
    """How the Printer is doing right now, as the caller knows it.

    Attributes:
        bar: The score a new score must be above to qualify now, or None until there is one.
        window_size: How many scores the window holds now.
        attempts_heard: How many attempts have been heard since the Printer started.
        attempts_scored: How many of them were scored.
        services: The light for each thing the Printer depends on, by name, in the order they are shown, for example {"mic": MonitorLight.UP}: up, waiting, down or
            none (see MonitorLight). The old True (up), False (down) and None (none) are taken too.
        algorithm: The name of the bar type in use, for example "decaying_quantile" ("" if not known).
        bar_description: One line saying how the BarKeeper works and how it is set (numbers only), shown beside the algorithm.
    """
    bar: Optional[float] = None
    window_size: int = 0
    attempts_heard: int = 0
    attempts_scored: int = 0
    services: Mapping[str, MonitorLight] = field(default_factory=dict)
    algorithm: str = ""
    bar_description: str = ""


def _ago(seconds: float) -> str:
    """How long ago, in a few words: 'just now', '42 s ago', '7 min ago', '1 h 05 min ago'."""
    seconds = max(0, int(seconds))
    if seconds < 5:
        return "just now"
    if seconds < 60:
        return f"{seconds} s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min ago"


def _clock_time(epoch: float) -> str:
    """The local time of day, hh:mm:ss."""
    return time.strftime("%H:%M:%S", time.localtime(epoch))


# Where a turn's hinge came from, in the turn page's words, by the attempt's kind. A kind not here shows as its own word.
_CAME_FROM = {"typed": "the keyboard", "speech": "the room: speech", "lyrics": "the room: lyrics", "room_tone": "the room: room tone"}


def _came_from(kind: Optional[str]) -> str:
    """Where a turn's hinge came from, for its page: 'the keyboard', 'the room: speech' and so on; 'unknown' if the turn did not say."""
    if kind is None:
        return "unknown"
    return _CAME_FROM.get(kind, kind)


def _snippet(text: str, chars: int) -> str:
    """The first `chars` characters of a hinge for the list, with an ellipsis if it was cut."""
    return text if len(text) <= chars else text[:chars].rstrip() + "…"


# The dark colours, written once: used for a device set to dark (until the icon is clicked) and for a page the icon has set to dark.
_DARK_COLOURS = ("color-scheme:dark; --bg:#16140f; --fg:#ece7dc; --muted:#a39d90; --line:#3a352b; --card:#1f1c15; --good:#5cc27a; --warn:#e3b341; --bad:#ff8a80; "
                 "--accent:#e0a36b; --dot:#f2efe6; --bar:#ff6b6b;")

_STYLE = """
:root { color-scheme:light; --bg:#fbfaf7; --fg:#1d1b18; --muted:#6b665e; --line:#dcd6c9; --card:#fff; --good:#1f7a3a; --warn:#9a6700; --bad:#b3261e; --accent:#7a3b12; --dot:#000; --bar:#d62828; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { %(dark)s } }
:root[data-theme="dark"] { %(dark)s }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font:16px/1.5 system-ui, sans-serif; }
main { max-width: 56rem; margin: 0 auto; padding: 1rem 16px 3rem; position: relative; }
.theme { position:absolute; top:.9rem; right:16px; background:none; border:1px solid var(--line); border-radius:8px; color:var(--muted); padding:.3rem; line-height:0; cursor:pointer; }
.theme:hover { color:var(--fg); }
h1 { padding-right: 3rem; }
h1 { font-size: 1.3rem; margin: .5rem 0 1rem; } h2 { font-size: 1.05rem; margin: 1.6rem 0 .5rem; }
a { color: var(--accent); }
.tiles { display:grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap:.6rem; }
.tile { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:.6rem .8rem; }
.tile b { display:block; font-size:1.35rem; } .tile span { color:var(--muted); font-size:.85rem; }
.services { text-wrap:balance; } .services span { margin-right:1rem; white-space:nowrap; } .up { color:var(--good); } .waiting { color:var(--warn); } .down { color:var(--bad); } .none { color:var(--muted); }
table { width:100%; border-collapse: collapse; background:var(--card); border:1px solid var(--line); border-radius:8px; }
th, td { text-align:left; padding:.5rem .6rem; border-bottom:1px solid var(--line); vertical-align: top; }
th { color:var(--muted); font-weight:600; font-size:.85rem; } td.num { text-align:right; font-variant-numeric: tabular-nums; }
pre { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:.7rem .9rem; white-space: pre-wrap; word-wrap: break-word; font: inherit; }
.chartbox { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:.4rem .5rem; margin:.6rem 0 .2rem; overflow-x:auto; }
.chart { width:100%; min-width:var(--chart-min-width, 0); height:auto; display:block; } .chart .grid, .chart .vgrid { stroke:var(--line); stroke-width:1; }
.chart .key { fill:var(--muted); font:10px system-ui, sans-serif; } .chart .dot { fill:var(--dot); } .chart .tick { fill:var(--line); } .chart .gap { fill:var(--card); } .chart .break { stroke:var(--muted); fill:none; stroke-width:1; }
.chart .bar { stroke:var(--bar); fill:none; } .chart .hit { fill:#e8872f; stroke:var(--bg); stroke-width:1; } .chart .reach { fill:none; pointer-events:all; }
.toggle { font:inherit; color:inherit; text-align:left; cursor:pointer; } .toggle:hover { border-color:var(--muted); }
.toggle.on { border-color:var(--accent); } .toggle.on b { color:var(--accent); }
.small { font-size:.8rem; }
.muted { color: var(--muted); } .facts td:first-child { color:var(--muted); width:11rem; }
@media (max-width: 40rem) { .hide-narrow { display:none; } }
""".replace("%(dark)s", _DARK_COLOURS)

# Runs in the head, before anything is drawn, so a saved choice is on the page from the first paint (no white flash for someone who chose dark).
_THEME_HEAD = """<script>try { var saved = localStorage.getItem('pom-theme'); if (saved === 'dark' || saved === 'light') { document.documentElement.setAttribute('data-theme', saved); } } catch (e) {}</script>"""

# The icon in the top right: a moon on a light page, a sun on a dark one. A click flips the page and the browser remembers it (this browser only).
_THEME_BUTTON = """<button type="button" id="theme" class="theme" aria-label="Switch between light and dark"></button>
<script>(function () {
  var button = document.getElementById('theme'), root = document.documentElement;
  var icons = {
    light: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
    dark: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
  };
  function isDark() {
    var chosen = root.getAttribute('data-theme');
    return chosen ? chosen === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches;
  }
  function draw() { button.innerHTML = isDark() ? icons.dark : icons.light; }
  button.addEventListener('click', function () {
    var next = isDark() ? 'light' : 'dark';
    root.setAttribute('data-theme', next);
    try { localStorage.setItem('pom-theme', next); } catch (e) {}
    draw();
  });
  draw();
})();</script>"""

_SCRIPT = """
(function () {
  var newest = %(newest)s;
  var chartBox = document.getElementById('chart');
  if (chartBox) { chartBox.scrollLeft = chartBox.scrollWidth; }     // a chart wider than the screen opens on "now", at its right end
  function set(name, value) { var el = document.querySelector('[data-stat="' + name + '"]'); if (el) el.textContent = value; }
  var toggle = document.getElementById('demo');
  function showDemo(on) {
    if (!toggle || typeof on !== 'boolean') { return; }
    toggle.classList.toggle('on', on); toggle.setAttribute('aria-pressed', on ? 'true' : 'false'); set('demo', on ? 'on' : 'off');
  }
  if (toggle) {
    toggle.addEventListener('click', function () {
      var next = toggle.getAttribute('aria-pressed') !== 'true';
      fetch('/api/demo', {method: 'POST', cache: 'no-store', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({on: next})})
        .then(function (r) { return r.json(); }).then(function (data) { showDemo(data.on); })
        .catch(function () { set('connection', 'connection lost, retrying'); });
    });
  }
  var silentToggle = document.getElementById('silent');
  function showSilent(on) {
    if (!silentToggle || typeof on !== 'boolean') { return; }
    silentToggle.classList.toggle('on', on); silentToggle.setAttribute('aria-pressed', on ? 'true' : 'false'); set('silent', on ? 'on' : 'off');
  }
  if (silentToggle) {
    silentToggle.addEventListener('click', function () {
      var next = silentToggle.getAttribute('aria-pressed') !== 'true';
      fetch('/api/silent', {method: 'POST', cache: 'no-store', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({on: next})})
        .then(function (r) { return r.json(); }).then(function (data) { showSilent(data.on); })
        .catch(function () { set('connection', 'connection lost, retrying'); });
    });
  }
  function drawChart() {
    var box = document.getElementById('chart');
    if (box) { fetch('/chart.svg', {cache: 'no-store'}).then(function (r) { return r.text(); }).then(function (svg) { box.innerHTML = svg; }); }
  }
  function poll() {
    drawChart();
    fetch('/api/turns', {cache: 'no-store'}).then(function (r) { return r.json(); }).then(function (data) {
      var s = data.stats;
      set('in_history', s.turns_in_history); set('per_hour', s.turns_per_hour); set('since_start', s.turns_since_start);
      set('last_ago', s.last_turn_ago); set('bar', s.bar_text); set('window', s.window_size); set('heard', s.attempts_heard);
      set('scored', s.attempts_scored); set('uptime', s.uptime); showDemo(s.demo); showSilent(s.silent);
      var latest = data.turns.length ? data.turns[0].id : null;
      if (latest !== newest) { location.reload(); }
      set('connection', '');
    }).catch(function () { set('connection', 'connection lost, retrying'); });
  }
  setInterval(poll, %(every)g * 1000);
})();
"""

_INDEX = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Printer monitor</title><style>{{ style|safe }}</style>{{ theme_head|safe }}</head>
<body><main>
{{ theme_button|safe }}
<h1>Printer of Mysteries <span class="muted">· monitor</span> <span class="down" data-stat="connection"></span></h1>
<div class="tiles">
  <div class="tile"><b data-stat="in_history">{{ s.turns_in_history }}</b><span>turns in the last {{ s.history_minutes }} min</span></div>
  <div class="tile"><b data-stat="per_hour">{{ s.turns_per_hour }}</b><span>an hour at that pace</span></div>
  <div class="tile"><b data-stat="last_ago">{{ s.last_turn_ago }}</b><span>last turn</span></div>
  <div class="tile"><b data-stat="bar">{{ s.bar_text }}</b><span>bar to beat now</span></div>
  <div class="tile"><b data-stat="window">{{ s.window_size }}</b><span>scores in the window</span></div>
  <div class="tile"><b><span data-stat="scored" style="font-size:inherit;color:inherit">{{ s.attempts_scored }}</span> / <span data-stat="heard" style="font-size:inherit;color:inherit">{{ s.attempts_heard }}</span></b><span>attempts scored / heard</span></div>
  <div class="tile"><b data-stat="since_start">{{ s.turns_since_start }}</b><span>turns since start</span></div>
  <div class="tile"><b data-stat="uptime">{{ s.uptime }}</b><span>up</span></div>
  {% if s.demo is not none %}<button type="button" id="demo" class="tile toggle{% if s.demo %} on{% endif %}" aria-pressed="{{ 'true' if s.demo else 'false' }}"><b data-stat="demo">{{ 'on' if s.demo else 'off' }}</b><span>demo mode</span></button>{% endif %}
  {% if s.silent is not none %}<button type="button" id="silent" class="tile toggle{% if s.silent %} on{% endif %}" aria-pressed="{{ 'true' if s.silent else 'false' }}"><b data-stat="silent">{{ 'on' if s.silent else 'off' }}</b><span>silent mode</span></button>{% endif %}
</div>
{% if services %}<p class="services">{% for name, light in services %}<span>{{ name }}: {% if light == 'none' %}<b class="muted">none</b>{% else %}<b class="{{ light }}">{{ 'DOWN' if light == 'down' else light }}</b>{% endif %}</span> {% endfor %}</p>{% endif %}
{% if s.algorithm or s.bar_description %}<p class="rule"><span class="muted">Bar type:</span> <b>{{ s.algorithm }}</b>{% if s.bar_description %} <span class="muted">&mdash; a score above {{ s.bar_description }}</span>{% endif %}</p>{% endif %}
{% if chart %}<div id="chart" class="chartbox" style="--chart-min-width: {{ chart_min_width }}px">{{ chart|safe }}</div>
<p class="muted small">Black dots: attempts. Red line: the bar each one had to beat. Orange: qualifiers (click one). The last {{ chart_minutes }} minutes.</p>{% endif %}
<h2>Turns, newest first</h2>
{% if rows %}
<table><thead><tr><th>Time</th><th class="num">Score</th><th class="num">Bar</th><th class="hide-narrow num">Window</th><th>Hinge</th></tr></thead><tbody>
{% for r in rows %}<tr>
  <td><a href="/turn/{{ r.id }}">{{ r.time }}</a><br><span class="muted">{{ r.ago }}</span></td>
  <td class="num">{{ r.score }}</td><td class="num">{{ r.bar }}</td><td class="hide-narrow num">{{ r.window_size }}</td>
  <td>{{ r.hinge }}</td></tr>{% endfor %}
</tbody></table>
{% else %}<p class="muted">No turns in the last {{ s.history_minutes }} minutes.</p>{% endif %}
<script>{{ script|safe }}</script>
</main></body></html>"""

_DETAIL = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Turn {{ r.id }}</title><style>{{ style|safe }}</style>{{ theme_head|safe }}</head>
<body><main>
{{ theme_button|safe }}
<p><a href="/">&larr; all turns</a></p>
<p class="nav">{% if older %}<a href="/turn/{{ older }}" rel="prev">&larr; Older</a>{% else %}<span class="muted">&larr; Older</span>{% endif %}
 &nbsp;·&nbsp; {% if newer %}<a href="/turn/{{ newer }}" rel="next">Newer &rarr;</a>{% else %}<span class="muted">Newer &rarr;</span>{% endif %}</p>
<h1>Turn {{ r.id }} <span class="muted">· {{ time }} ({{ ago }})</span></h1>
<h2>Hinge</h2>
<pre>{{ hinge }}</pre>
<table class="facts"><tbody>
<tr><td>Score</td><td>{{ score }}</td></tr>
<tr><td>Bar it had to beat</td><td>{{ bar }}</td></tr>
<tr><td>Scores in the window</td><td>{{ r.window_size }}</td></tr>
<tr><td>Came from</td><td>{{ came_from }}</td></tr>
<tr><td>Heard</td><td>{{ ago }}</td></tr>
{% if rule %}<tr><td>Bar type</td><td>{{ rule }}</td></tr>{% endif %}
</tbody></table>
<h2>Portent</h2>
{% if portent %}
<pre>{{ portent.text }}</pre>
<p class="muted">{{ portent.words }} words, written in {{ seconds }} s{% if portent.cut_off %}, cut off at the most it may write{% endif %}.</p>
<h2>Exemplars the oracle was shown</h2>
{% for passage in portent.exemplars %}<p class="muted">{{ passage.id }} · {{ passage.shelf }}</p><pre>{{ passage.text }}</pre>
{% else %}<p class="muted">None.</p>{% endfor %}
{% else %}<p class="muted">No portent could be had for this turn.</p>{% endif %}
</main></body></html>"""


class MonitorSite:
    """The monitoring site.

    Attributes:
        logger: Where this class says what it has to say (a LogRecorder from the Bookkeeper).
        app: The Flask application, or None if a password is required and there is none (the site cannot run).
        monitor: The `[monitor]` settings it reads: `require_password`, the password, `show_attempt_text`, `poll_seconds`, `hinge_snippet_chars` and `password_on_localhost`.
        chart: The `[chart]` settings that shape the chart and say how many minutes it shows.
    """

    def __init__(self, history: TurnHistory, monitor: MonitorSettings, chart: ChartSettings,
                 status_source: Optional[Callable[[], MonitorStatus]] = None,
                 clock: Callable[[], float] = time.time, strict: Optional[bool] = None, notebook: Optional[ChartNotebook] = None,
                 stream_now: Optional[Callable[[], float]] = None, stream_began_at: Optional[float] = None,
                 demo=None, bookkeeper: Optional[Bookkeeper] = None, silent=None):
        """Args:
            history: Where the turns are read from.
            monitor: The `[monitor]` settings. Its password is the site's; the site does not run without one while `require_password` is true,
                and asks nobody while it is false. `show_attempt_text` false hides the
                words of every attempt everywhere, leaving numbers only. `password_on_localhost` false lets a request from the Printer's own machine in
                without the password (see `_from_this_machine`).
            chart: The `[chart]` settings that shape the chart.
            status_source: A function returning the MonitorStatus now; optional.
            clock: Returns seconds since the epoch; injected so tests need not wait.
            strict: Raise MonitorSiteError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
            notebook: A ChartNotebook to draw the chart from; without one the page has no chart.
            stream_now: Returns the stream time now, the chart's right edge, so the chart moves through silence; without it the edge is the newest attempt.
            stream_began_at: The stream time at which listening began; a quiet start (no attempt for longer than the longest silence) is drawn as a
                silence too, as long as the notebook still holds every attempt since then.
            demo: The DemoModeSwitch (anything with `on` and `turn(on, by)`) the page's tile shows and flips; None for no tile.
            silent: The SilentModeSwitch (the same kind of thing) the page's second tile shows and flips; None for no tile.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, MonitorSiteError, DEBUG, strict)
        self._history = history
        self.monitor, self.chart = monitor, chart
        self._status_source = status_source
        self._notebook = notebook
        self._clock = clock
        self._stream_now = stream_now
        self._stream_began_at = stream_began_at
        self._demo = demo
        self._silent = silent
        self._started_at = clock()
        self._server = None
        self._thread: Optional[threading.Thread] = None
        self.app: Optional[Flask] = None
        if monitor.password_missing:
            self.logger.critical("the monitoring site needs a password and none was set (put one under [monitor] in "
                                 "config/pom.local.toml), so it will not start")
            return
        self._password = monitor.password.encode("utf-8")
        if not monitor.require_password:
            self.logger.info("the monitoring site asks for no password ([monitor] require_password is false): anyone who can reach it can read it")
        self.app = self._build_app()

    # --- Starting and stopping ------------------------------------------------------

    def start(self, host: str, port: int) -> bool:
        """Starts serving in a thread of its own. True if it is running; False (the log says why) if not."""
        if self.app is None or self._server is not None:
            return self._server is not None
        try:
            self._server = make_server(host, port, self.app, threaded=True, request_handler=_PollingRequestHandler)
        except (OSError, OverflowError, ValueError, SystemExit) as problem:      # werkzeug exits the process if the port is taken
            self.logger.critical("the monitoring site could not listen on port %s (%s); it is not running", port, type(problem).__name__)
            return False
        self._thread = threading.Thread(target=self._server.serve_forever, name="monitor-site", daemon=True)
        self._thread.start()
        self.logger.info("monitoring site listening on port %d", self._server.server_port)
        return True

    @property
    def port(self) -> Optional[int]:
        """The port it is listening on (useful when asked for port 0), or None if it is not running."""
        return self._server.server_port if self._server is not None else None

    def stop(self) -> None:
        """Stops serving. Safe to call more than once."""
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    # --- What the pages say ---------------------------------------------------------

    def _status(self) -> MonitorStatus:
        """The caller's status, or an empty one if there is no holding or it fails."""
        if self._status_source is None:
            return MonitorStatus()
        try:
            status = self._status_source()
            if isinstance(status, MonitorStatus):
                return status
            self.logger.warning("the status function did not return a MonitorStatus; the page shows no state")
        except Exception as problem:               # a failing status function must never take the page down
            self.logger.warning("the status function failed (%s); the page shows no state", type(problem).__name__)
        return MonitorStatus()

    def _stats(self, records) -> dict:
        """The numbers at the top of the page, as text where they are shown as text."""
        now = self._clock()
        status = self._status()
        span = self._history.max_age_seconds
        uptime = _ago(now - self._started_at).replace(" ago", "")
        lately = [record for record in records if now - record.at <= span]       # the tiles are about the last `span`; an older turn is listed only because the chart still shows its dot
        return {
            "turns_in_history": len(lately),
            "turns_per_hour": f"{len(lately) * 3600 / span:.1f}",
            "history_minutes": f"{span / 60:g}",
            "turns_since_start": self._history.total_added,
            "last_turn_ago": _ago(now - records[0].at) if records else "none yet",
            "bar": status.bar,
            "bar_text": f"{status.bar:.2f}" if isinstance(status.bar, (int, float)) else "none yet",
            "window_size": status.window_size,
            "attempts_heard": status.attempts_heard,
            "attempts_scored": status.attempts_scored,
            "uptime": "just started" if uptime == "just now" else uptime,
            "services": {str(name): str(MonitorLight.of(light)) for name, light in dict(status.services).items()},
            "algorithm": str(status.algorithm or ""),
            "bar_description": str(status.bar_description or ""),
            "demo": self._switch_on(self._demo, "demo mode"),
            "silent": self._switch_on(self._silent, "silent mode"),
        }

    def _switch_on(self, switch, mode: str) -> Optional[bool]:
        """Whether a mode's switch is on, or None if there is no switch (no tile) or it cannot be asked (a warning; the page goes on)."""
        if switch is None:
            return None
        try:
            return switch.on is True
        except Exception as problem:               # a failing switch must never take the page down
            self.logger.warning("the %s switch could not be asked (%s); the page shows no tile", mode, type(problem).__name__)
            return None

    def _flip(self, switch, mode: str):
        """Turns a mode's switch to what the page's script asked for, and answers with where it is now (JSON `{"on": ...}`)."""
        if switch is None:
            abort(404)
        if not request.is_json:              # only the page's own script sends JSON; a form on another site cannot
            abort(415)
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or "on" not in body:
            abort(400)
        try:
            on = switch.turn(body["on"], by="the monitor")
        except Exception as problem:         # a failing switch must never take the page down
            self.logger.warning("the %s switch could not be flipped (%s)", mode, type(problem).__name__)
            abort(500)
        return jsonify({"on": on is True})

    def _hinge_text(self, record: TurnRecord, short: bool) -> str:
        if not self.monitor.show_attempt_text:
            return "(hidden)"
        return _snippet(record.hinge, self.monitor.hinge_snippet_chars) if short else record.hinge

    @staticmethod
    def _bar_text(record: TurnRecord) -> str:
        return f"{record.bar:.2f}" if record.bar is not None else "none yet"

    def _neighbours(self, record_id: int):
        """The numbers of the next newer and the next older turn still on the page (None where there is none)."""
        ids = [record.id for record in self._history.recent()]            # newest first
        if record_id not in ids:
            return None, None
        at = ids.index(record_id)
        return (ids[at - 1] if at > 0 else None), (ids[at + 1] if at + 1 < len(ids) else None)

    def _chart_min_width(self) -> float:
        """The chart's narrowest width on the screen, in pixels: `screen_height_pixels` at the drawing's own shape. A screen narrower than this
        scrolls the chart's box sideways instead of shrinking the chart."""
        return self.chart.screen_height_pixels * self.chart.drawing_width / self.chart.drawing_height

    def _chart(self) -> str:
        """The chart as SVG, or "" if there is no notebook. Qualifier dots link to the records still on the page."""
        if self._notebook is None:
            return ""
        links = {record.heard_at: record.id for record in self._history.recent()}
        if self._stream_now is None:
            return render_score_chart(self._notebook.recent(self.chart.window_minutes * 60.0), links, self.chart, show_attempt_text=self.monitor.show_attempt_text)
        now = self._stream_now()
        points = self._notebook.recent()
        # the ticks across the whole chart come from the notebook alone: the page never sees the bar, only what the notebook was given to keep
        ticks = [(tick.at, tick.score, tick.bar) for tick in self._notebook.ticks_up_to(now)]
        began_at = self._stream_began_at if self._notebook.holds_everything else None                  # else the start is no longer in what is drawn
        return render_score_chart(points, links, self.chart, ticks=ticks, now=now, bar_now=self._status().bar, began_at=began_at,
                                  show_attempt_text=self.monitor.show_attempt_text)

    def _row(self, record: TurnRecord, now: float) -> dict:
        return {"id": record.id, "time": _clock_time(record.at), "ago": _ago(now - record.at),
                "score": f"{record.score:.2f}", "bar": self._bar_text(record), "window_size": record.window_size,
                "hinge": self._hinge_text(record, short=True)}

    # --- The application ------------------------------------------------------------

    @staticmethod
    def _from_this_machine() -> bool:
        """True if the request came from the Printer's own machine: the connection's own address is loopback (127.0.0.1, ::1, or an IPv4 address
        in IPv6 dress) and nothing says it was passed on by a proxy (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`). A proxy running on the Printer
        would make every request look local, so a request that names one is treated as coming from elsewhere. The address is the connection's, which a
        client cannot choose; a header is only ever used to say no."""
        if any(name in request.headers for name in ("X-Forwarded-For", "Forwarded", "X-Real-IP")):
            return False
        try:
            address = ipaddress.ip_address(request.remote_addr or "")
        except ValueError:
            return False
        if address.version == 6 and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        return address.is_loopback

    def _authorized(self) -> bool:
        """True if no password is asked for (`require_password` off), or the request carries the right password (any user name), compared in
        constant time, or comes from this machine and `password_on_localhost` is off."""
        if not self.monitor.require_password:
            return True
        if not self.monitor.password_on_localhost and self._from_this_machine():
            return True
        auth = request.authorization
        given = (auth.password or "").encode("utf-8") if auth is not None and auth.type == "basic" else b""
        return hmac.compare_digest(given, self._password)

    def _build_app(self) -> Flask:
        app = Flask(__name__)

        @app.before_request
        def require_password():
            if not self._authorized():
                return Response("A password is needed.", 401, {"WWW-Authenticate": f'Basic realm="{REALM}", charset="UTF-8"'})

        @app.after_request
        def add_security_headers(response):
            for name, value in SECURITY_HEADERS.items():
                response.headers.setdefault(name, value)
            return response

        @app.get("/")
        def index():
            records = self._history.recent()
            stats = self._stats(records)
            now = self._clock()
            script = _SCRIPT % {"newest": records[0].id if records else "null", "every": self.monitor.poll_seconds}
            return render_template_string(_INDEX, style=_STYLE, theme_head=_THEME_HEAD, theme_button=_THEME_BUTTON, script=script, s=stats, chart=self._chart(), chart_minutes=f"{self.chart.window_minutes:g}",
                                          chart_min_width=f"{self._chart_min_width():.0f}",
                                          services=list(stats["services"].items()),
                                          rows=[self._row(record, now) for record in records])

        @app.get("/chart.svg")
        def chart_svg():
            if self._notebook is None:
                abort(404)
            return Response(self._chart(), mimetype="image/svg+xml")

        @app.get("/turn/<int:record_id>")
        def detail(record_id: int):
            record = self._history.get(record_id)
            if record is None:
                abort(404)
            portent = record.portent
            newer, older = self._neighbours(record_id)
            status = self._status()
            rule = " - ".join(part for part in (str(status.algorithm or ""), str(status.bar_description or "")) if part)
            return render_template_string(
                _DETAIL, style=_STYLE, theme_head=_THEME_HEAD, theme_button=_THEME_BUTTON, r=record, newer=newer, older=older, rule=rule, time=_clock_time(record.at), ago=_ago(self._clock() - record.at),
                hinge=self._hinge_text(record, short=False), score=f"{record.score:.2f}", bar=self._bar_text(record),
                came_from=_came_from(record.kind), portent=portent,
                seconds=f"{portent.seconds:.1f}" if portent is not None else "")

        @app.get("/api/turns")
        def api_turns():
            records = self._history.recent()
            stats = self._stats(records)
            now = self._clock()
            turns = []
            for record in records:
                item = {"id": record.id, "at": record.at, "ago": _ago(now - record.at), "heard_at": record.heard_at,
                        "score": record.score, "bar": record.bar, "window_size": record.window_size, "kind": record.kind,
                        "has_portent": record.portent is not None}
                if self.monitor.show_attempt_text:
                    item["hinge"] = record.hinge
                if record.portent is not None:
                    item.update(portent=record.portent.text, words=record.portent.words, seconds=record.portent.seconds,
                                cut_off=record.portent.cut_off, exemplars=[passage.id for passage in record.portent.exemplars])
                turns.append(item)
            return jsonify({"stats": stats, "turns": turns})

        @app.post("/api/demo")
        def api_demo():
            return self._flip(self._demo, "demo mode")

        @app.post("/api/silent")
        def api_silent():
            return self._flip(self._silent, "silent mode")

        return app
