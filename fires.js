'use strict';

const refreshMs = 5 * 60 * 1000;
const staleMs = 3 * 60 * 60 * 1000;
const futureToleranceMs = 10 * 60 * 1000;
const refreshFailure = 'Couldn’t refresh fire calls.';
const statusNode = document.querySelector('#fire-status');
const updated = document.querySelector('#fire-updated');
const events = document.querySelector('#fire-events');
const tulsaTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/Chicago', timeZoneName: 'short', year: 'numeric', month: 'short',
  day: 'numeric', hour: 'numeric', minute: '2-digit'
});
let current = null;

function utcTime(value) {
  if (typeof value !== 'string') return NaN;
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?Z$/.exec(value);
  if (!match || match[0] !== value) return NaN;
  const instant = Date.parse(value);
  const milliseconds = (match[2] || '').padEnd(3, '0').slice(0, 3);
  return Number.isFinite(instant) && new Date(instant).toISOString() === `${match[1]}.${milliseconds}Z`
    ? instant : NaN;
}

function timeElement(value, instant) {
  const element = document.createElement('time');
  element.dateTime = value;
  element.textContent = tulsaTime.format(instant);
  return element;
}

function showStatus(failed) {
  let message = 'Fire calls are unavailable.';
  if (current) {
    const paused = Date.now() - current.instant > staleMs;
    if (paused) message = failed ? `Updates paused. ${refreshFailure}` : 'Updates paused.';
    else if (failed) message = refreshFailure;
    else if (!current.eventCount) message = 'None were reported recently.';
    else message = 'Latest scanner-reported calls.';
  }
  if (statusNode.textContent !== message) statusNode.textContent = message;
}

function showFeed(feed) {
  const instant = utcTime(feed?.updated_at);
  if (!Number.isFinite(instant) || instant - Date.now() > futureToleranceMs) {
    current = null;
    events.replaceChildren();
    updated.replaceChildren();
    updated.hidden = true;
  } else {
    if (!Array.isArray(feed.events)) throw new Error('Invalid feed events');
    const parsed = feed.events.map((event) => {
      const occurred = utcTime(event?.occurred_at);
      if (!Number.isFinite(occurred) || typeof event.area !== 'string' || !event.area.trim()) {
        throw new Error('Invalid feed event');
      }
      return { event, occurred };
    });
    const cards = parsed.slice(0, 5).map(({ event, occurred }) => {
      const card = document.createElement('li');
      const title = document.createElement('h3');
      title.textContent = 'Structure fire call';
      const area = document.createElement('p');
      area.textContent = event.area;
      card.append(title, area, timeElement(event.occurred_at, occurred));
      return card;
    });
    current = { instant, eventCount: cards.length };
    updated.replaceChildren('Last update ', timeElement(feed.updated_at, instant));
    updated.hidden = false;
    events.replaceChildren(...cards);
  }
  showStatus(false);
}

async function refresh() {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20000);
  try {
    const response = await fetch('incidents.json', { cache: 'no-store', signal: controller.signal });
    if (!response.ok) throw new Error('Feed request failed');
    showFeed(await response.json());
  } catch {
    showStatus(true);
  } finally {
    clearTimeout(timeout);
  }
}

refresh();
setInterval(refresh, refreshMs);
