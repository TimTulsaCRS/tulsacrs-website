const photoPath = /^photos\/[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*\.webp$/;
const interval = 6000;

async function readPhotos() {
  try {
    const response = await fetch('photos/hero.json', { mode: 'same-origin' });
    if (!response.ok) return [];
    const photos = await response.json();
    return Array.isArray(photos) && photos.every((photo) =>
      typeof photo?.src === 'string' && photoPath.test(photo.src) &&
      typeof photo.alt === 'string' && photo.alt.trim()) ? photos : [];
  } catch {
    return [];
  }
}

async function loadPhoto({ src, alt }) {
  const image = new Image();
  image.alt = alt;
  image.src = src;
  try {
    await image.decode();
    return image;
  } catch {
    return null;
  }
}

async function start(panel) {
  const photos = await readPhotos();
  const loads = [];

  async function nextPhoto(after) {
    const count = photos.length - (after < 0 ? 0 : 1);
    for (let offset = 1; offset <= count; offset++) {
      const index = (after + offset) % photos.length;
      const image = await (loads[index] ??= loadPhoto(photos[index]));
      if (image) return { index, image };
    }
    return null;
  }

  const first = await nextPhoto(-1);
  if (!first) return;

  let current = first;
  panel.replaceChildren(first.image);
  if (photos.length < 2) return;

  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  let hovered = panel.matches(':hover');
  let timer;

  function schedule() {
    clearTimeout(timer);
    timer = undefined;
    if (hovered || motion.matches) return;

    const next = nextPhoto(current.index);
    const ticket = setTimeout(async () => {
      const photo = await next;
      if (timer !== ticket || !photo) return;
      current = photo;
      panel.replaceChildren(photo.image);
      schedule();
    }, interval);
    timer = ticket;
  }

  panel.addEventListener('pointerenter', () => {
    hovered = true;
    schedule();
  });
  panel.addEventListener('pointerleave', () => {
    hovered = false;
    schedule();
  });
  motion.addEventListener('change', () => {
    if (motion.matches && current !== first) {
      current = first;
      panel.replaceChildren(first.image);
    }
    schedule();
  });
  schedule();
}

const panel = document.querySelector('[data-photo="hero"]');
if (panel) start(panel);
