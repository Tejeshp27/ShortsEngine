// =============================================================
// static/review.js — the fast review page (/review)
//
// One clip at a time. The whole waiting queue arrives inside the page as
// data (a <script type="application/json"> block), so showing the next
// clip needs no page load: this file swaps the video and the title, and
// sends each decision to the server in the background.
//
//   post: open confirmation with Post, swipe right, or P / →
//   reject:   one tap on a reason (or its number key); swipe left or R
//             only brings the reasons forward, because a rejection
//             always needs a reason
//
// Nothing secret is in this file. Each decision carries the page's form
// token and is checked by the server like every other form.
// =============================================================

const review = document.querySelector('[data-review]');
const reviewData = document.getElementById('review-data');

if (review && reviewData) {
  const items = JSON.parse(reviewData.textContent);
  const formToken = review.dataset.token;

  // The parts of the page this script changes.
  const card = review.querySelector('[data-card]');
  const video = review.querySelector('[data-video]');
  const preload = review.querySelector('[data-preload]');
  const soundButton = review.querySelector('[data-sound]');
  const title = review.querySelector('[data-title]');
  const meta = review.querySelector('[data-meta]');
  const warnings = review.querySelector('[data-warnings]');
  const earlier = review.querySelector('[data-earlier]');
  const reasonsBox = review.querySelector('[data-reasons]');
  const reasonButtons = Array.from(review.querySelectorAll('[data-reason]'));
  const severalBox = review.querySelector('[data-several]');
  const rejectSeveral = review.querySelector('[data-reject-several]');
  const noteBox = review.querySelector('[data-note]');
  const backButton = review.querySelector('[data-back]');
  const editLink = review.querySelector('[data-edit]');
  const toast = review.querySelector('[data-toast]');
  const doneBox = review.querySelector('[data-done]');
  const progress = document.querySelector('[data-progress]');
  const pace = document.querySelector('[data-pace]');
  const hintApprove = review.querySelector('[data-hint-approve]');
  const hintReject = review.querySelector('[data-hint-reject]');

  // The keys that pick a reason, in the order of the reason buttons.
  const REASON_KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '='];
  // How far (in pixels) a finger must travel sideways to count as a swipe.
  const SWIPE_DISTANCE = 90;

  let index = 0;              // which clip is on screen
  let busy = false;           // true while a decision is being saved
  let shownAt = Date.now();   // when the current clip appeared (for the pace)
  const startedAt = Date.now();
  const saved = {};           // Rejections saved in this session.
  const secondsPerClip = [];  // how long each decision took
  let toastTimer = null;

  function showToast(message, isError) {
    // A short message at the bottom of the screen that goes away by itself.
    toast.textContent = message;
    toast.classList.toggle('fr-toast-error', Boolean(isError));
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.hidden = true; }, isError ? 5000 : 2200);
  }

  function playWithSound() {
    // Browsers only allow sound after the person has touched the page.
    // If sound is refused, play silently and offer a "Tap for sound" button.
    video.muted = false;
    const started = video.play();
    if (started && started.catch) {
      started.catch(() => {
        video.muted = true;
        video.play().catch(() => {});
        soundButton.hidden = false;
      });
    }
  }

  function clearReasons() {
    // Un-press every reason button and hide the "Reject" button of several-reasons mode.
    for (const button of reasonButtons) button.setAttribute('aria-pressed', 'false');
    rejectSeveral.hidden = true;
  }

  function pressedReasons() {
    // The reason codes currently pressed (several-reasons mode).
    return reasonButtons.filter((button) => button.getAttribute('aria-pressed') === 'true')
      .map((button) => button.dataset.reason);
  }

  // Playback speed: F (or the Speed button) steps 1x → 1.5x → 2x → 1x and the
  // choice stays for the next clips, so a long queue can be watched faster.
  const SPEEDS = [1, 1.5, 2];
  let speedIndex = 0;
  const speedButton = review.querySelector('[data-speed]');

  function applySpeed() {
    // Setting a new src resets playbackRate to defaultPlaybackRate, so both are set.
    video.defaultPlaybackRate = SPEEDS[speedIndex];
    video.playbackRate = SPEEDS[speedIndex];
    if (speedButton) speedButton.textContent = `Speed ${SPEEDS[speedIndex]}×`;
  }

  function nextSpeed() {
    // Move to the next speed in the list (after 2x comes 1x again).
    speedIndex = (speedIndex + 1) % SPEEDS.length;
    applySpeed();
  }

  function jump(seconds) {
    // Move the clip forward or back by a few seconds (J / L keys).
    video.currentTime = Math.max(0, Math.min(video.duration || 0, video.currentTime + seconds));
  }

  function showClip() {
    // Put clip number `index` on screen, or the summary when the queue is done.
    if (index >= items.length) {
      showSummary();
      return;
    }
    const item = items[index];
    video.src = item.video_url;
    applySpeed();
    soundButton.hidden = true;
    title.textContent = item.title;
    const parts = [];
    if (item.streamer) parts.push(item.streamer);
    if (item.seconds) parts.push(`${Math.round(item.seconds)} s`);
    if (item.hook) parts.push(`on screen: “${item.hook}”`);
    meta.textContent = parts.join(' · ');
    progress.textContent = `Clip ${index + 1} of ${items.length}`;

    // "Needs review" notes (layout, safety): shown so a flagged clip is never approved by reflex.
    warnings.textContent = '';
    for (const text of item.warnings) {
      const line = document.createElement('li');
      line.textContent = text;
      warnings.appendChild(line);
    }
    warnings.hidden = item.warnings.length === 0;

    // Coming back to a clip that already has a decision from this session.
    if (saved[item.id]) {
      earlier.textContent = `You ${saved[item.id].replace(/_/g, ' ')} this clip. Decide again to change it.`;
      earlier.hidden = false;
    } else {
      earlier.hidden = true;
    }

    editLink.href = item.edit_url;
    review.querySelector('[data-post-clip]').disabled = !item.post;
    backButton.disabled = index === 0;
    noteBox.value = '';
    clearReasons();
    shownAt = Date.now();
    playWithSound();

    // Load the next clip quietly so it starts at once.
    if (index + 1 < items.length) preload.src = items[index + 1].video_url;
  }

  function showSummary() {
    // The queue is done: hide the clip and say what was decided.
    video.pause();
    video.removeAttribute('src');
    for (const part of review.querySelectorAll('.fr-card, .fr-info, .fr-actions')) part.hidden = true;
    const rejected = Object.keys(saved).length;
    const skipped = items.length - rejected;
    const minutes = Math.max(1, Math.round((Date.now() - startedAt) / 60000));
    let text = `You rejected ${rejected} in about ${minutes} minute${minutes === 1 ? '' : 's'}`;
    if (secondsPerClip.length) text += ` (average ${averageSeconds()} s per clip)`;
    text += '.';
    if (skipped > 0) text += ` ${skipped} skipped clip${skipped === 1 ? ' is' : 's are'} still waiting.`;
    review.querySelector('[data-summary]').textContent = text;
    progress.textContent = 'Done';
    doneBox.hidden = false;
  }

  function averageSeconds() {
    // The average time per decision in this session, as a whole number of seconds.
    let total = 0;
    for (const seconds of secondsPerClip) total += seconds;
    return Math.round(total / secondsPerClip.length);
  }

  function postClip() {
    // Right swipes and keyboard shortcuts open the same confirmation as a click.
    if (busy || index >= items.length) return;
    const item = items[index];
    if (!item.post) {
      showToast('Check the clip file and posting destinations first.', true);
      return;
    }
    if (!window.confirm('Post this saved clip to ' + item.post.targets + '? It may go public immediately. TikTok requires posting from the inbox.')) return;
    busy = true;
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = '/review/' + item.id + '/post';
    const fields = {form_token: formToken, confirmed: 'true', notes: noteBox.value.trim(),
                    submission_id: item.post.submission_id, revision: item.post.revision};
    for (const [name, value] of Object.entries(fields)) {
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = name;
      input.value = value;
      form.append(input);
    }
    document.body.append(form);
    form.submit();
  }

  async function decide(decision, reasons) {
    // Save one decision on the server, then move to the next clip.
    if (busy || index >= items.length) return;
    busy = true;
    const item = items[index];
    const form = new FormData();
    form.append('decision', decision);
    form.append('notes', noteBox.value.trim());
    form.append('form_token', formToken);
    for (const reason of reasons) form.append('reasons', reason);
    try {
      const response = await fetch(`/review/${item.id}/decide`, {method: 'POST', body: form});
      let answer = null;
      if ((response.headers.get('content-type') || '').includes('application/json')) answer = await response.json();
      if (!response.ok || !answer || !answer.ok) {
        // Nothing was saved. Stay on this clip and say why.
        const why = answer && (answer.error || answer.detail);
        showToast(why || 'Not saved. Reload the page (your login may have ended).', true);
        return;
      }
      saved[item.id] = answer.decision;
      secondsPerClip.push((Date.now() - shownAt) / 1000);
      pace.textContent = `average ${averageSeconds()} s per clip`;
      showToast(answer.decision === 'rejected' ? 'Rejected' : 'Approved' +
        (answer.decision === 'approved_with_edits' ? ' (with your edits)' : ''));
      index += 1;
      showClip();
    } catch (error) {
      showToast('Connection problem: not saved. Try again.', true);
    } finally {
      busy = false;
    }
  }

  function bringReasonsForward() {
    // A rejection needs a reason: highlight the reason buttons and scroll them into view.
    reasonsBox.classList.add('fr-attention');
    reasonsBox.scrollIntoView({behavior: 'smooth', block: 'center'});
    reasonButtons[0].focus({preventScroll: true});
    setTimeout(() => reasonsBox.classList.remove('fr-attention'), 2500);
  }

  function chooseReason(button) {
    // One tap rejects with that reason; in several-reasons mode a tap only presses the button.
    if (severalBox.checked) {
      const pressed = button.getAttribute('aria-pressed') === 'true';
      button.setAttribute('aria-pressed', pressed ? 'false' : 'true');
      const count = pressedReasons().length;
      rejectSeveral.hidden = count === 0;
      rejectSeveral.textContent = `Reject with ${count} reason${count === 1 ? '' : 's'}`;
      return;
    }
    decide('rejected', [button.dataset.reason]);
  }

  function skip() {
    // Leave this clip waiting and show the next one.
    if (busy || index >= items.length) return;
    index += 1;
    showClip();
  }

  function goBack() {
    // Show the clip before this one again (to change a decision made too fast).
    if (busy || index === 0) return;
    if (index >= items.length) {
      // Coming back from the summary: show the clip parts again.
      for (const part of review.querySelectorAll('.fr-card, .fr-info, .fr-actions')) part.hidden = false;
      doneBox.hidden = true;
    }
    index -= 1;
    showClip();
  }

  // --- Buttons ---------------------------------------------------
  review.querySelector('[data-post-clip]').addEventListener('click', () => postClip());
  for (const button of reasonButtons) button.addEventListener('click', () => chooseReason(button));
  rejectSeveral.addEventListener('click', () => decide('rejected', pressedReasons()));
  severalBox.addEventListener('change', clearReasons);
  review.querySelector('[data-skip]').addEventListener('click', skip);
  backButton.addEventListener('click', goBack);
  soundButton.addEventListener('click', () => {
    video.muted = false;
    soundButton.hidden = true;
    video.play().catch(() => {});
  });
  const helpToggle = document.querySelector('[data-help-toggle]');
  const help = document.querySelector('[data-help]');
  if (helpToggle && help) {
    helpToggle.addEventListener('click', () => {
      help.hidden = !help.hidden;
      helpToggle.setAttribute('aria-expanded', String(!help.hidden));
    });
  }

  // --- Swipes (phones) -------------------------------------------
  let touchStartX = 0;
  let touchStartY = 0;
  let swiping = false;

  function resetCard() {
    // Put the clip back in the middle and hide the swipe labels.
    card.style.transition = 'transform .18s ease';
    card.style.transform = '';
    hintApprove.style.opacity = 0;
    hintReject.style.opacity = 0;
  }

  card.addEventListener('touchstart', (event) => {
    const touch = event.touches[0];
    const box = card.getBoundingClientRect();
    // The bottom strip belongs to the player's own controls (the time bar is dragged sideways).
    swiping = event.touches.length === 1 && touch.clientY < box.bottom - 60;
    touchStartX = touch.clientX;
    touchStartY = touch.clientY;
    card.style.transition = 'none';
  }, {passive: true});

  card.addEventListener('touchmove', (event) => {
    if (!swiping) return;
    const moveX = event.touches[0].clientX - touchStartX;
    const moveY = event.touches[0].clientY - touchStartY;
    if (Math.abs(moveY) > Math.abs(moveX)) return;   // an up/down scroll, not a swipe
    card.style.transform = `translateX(${moveX}px) rotate(${moveX / 40}deg)`;
    const strength = Math.min(1, Math.abs(moveX) / SWIPE_DISTANCE);
    hintApprove.style.opacity = moveX > 0 ? strength : 0;
    hintReject.style.opacity = moveX < 0 ? strength : 0;
  }, {passive: true});

  card.addEventListener('touchend', (event) => {
    if (!swiping) return;
    swiping = false;
    const moveX = event.changedTouches[0].clientX - touchStartX;
    const moveY = event.changedTouches[0].clientY - touchStartY;
    resetCard();
    if (Math.abs(moveX) < SWIPE_DISTANCE || Math.abs(moveY) > Math.abs(moveX)) return;
    if (moveX > 0) postClip();
    else bringReasonsForward();
  });
  card.addEventListener('touchcancel', () => { swiping = false; resetCard(); });

  // --- Keyboard (desktop) ----------------------------------------
  document.addEventListener('keydown', (event) => {
    // Typing a note must not post or reject anything.
    const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName) && event.target.type !== 'checkbox';
    if (typing || event.metaKey || event.ctrlKey || event.altKey) return;
    const key = event.key.toLowerCase();
    const reasonNumber = REASON_KEYS.indexOf(event.key);
    if (key === 'p' || event.key === 'ArrowRight') {
      postClip();
    } else if (key === 'r' || event.key === 'ArrowLeft') {
      bringReasonsForward();
    } else if (reasonNumber !== -1 && reasonNumber < reasonButtons.length) {
      chooseReason(reasonButtons[reasonNumber]);
    } else if (event.key === 'Enter' && severalBox.checked && pressedReasons().length) {
      decide('rejected', pressedReasons());
    } else if (event.key === ' ') {
      if (video.paused) video.play().catch(() => {});
      else video.pause();
    } else if (key === 'm') {
      video.muted = !video.muted;
    } else if (key === 's') {
      skip();
    } else if (key === 'b') {
      goBack();
    } else if (key === 'f') {
      nextSpeed();
    } else if (key === 'j') {
      jump(-5);
    } else if (key === 'l') {
      jump(5);
    } else if (key === 'e') {
      if (index < items.length) location.href = items[index].edit_url;
    } else {
      return;   // not one of ours: let the browser handle it
    }
    event.preventDefault();
  });

  if (speedButton) speedButton.addEventListener('click', nextSpeed);

  showClip();
}
