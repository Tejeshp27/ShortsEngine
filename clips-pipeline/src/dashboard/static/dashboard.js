// Poll a private job page while it is active; reload once when the job finishes.
// No provider tokens or private content are stored in this public JavaScript file.
const jobPanel = document.querySelector('[data-job-id]');
if (jobPanel && ['queued', 'running'].includes(jobPanel.dataset.jobStatus)) {
  let polling = true;
  async function refreshJob() {
    // Read progress for the current job; stop if the login session has expired.
    try {
      const response = await fetch(`/jobs/${jobPanel.dataset.jobId}/status`, {cache: 'no-store'});
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
        polling = false;
        document.querySelector('#job-stage').textContent = 'Refresh this page to check your login and job status.';
        return;
      }
      const job = await response.json();
      document.querySelector('#job-progress').value = job.progress;
      document.querySelector('#job-stage').textContent = job.stage;
      if (!['queued', 'running'].includes(job.status)) {
        polling = false;
        location.reload();
      }
    } catch {
      document.querySelector('#job-stage').textContent = 'Connection interrupted. Checking again shortly…';
    }
    if (polling) setTimeout(refreshJob, 2500);
  }
  setTimeout(refreshJob, 1500);
}

// ---------------------------------------------------------------
// Clip review page (templates/clip_detail.html)
// ---------------------------------------------------------------

// Title ideas: clicking one copies it into the title box.
for (const ideaButton of document.querySelectorAll('[data-fill-title]')) {
  ideaButton.addEventListener('click', () => {
    document.querySelector('#post-title').value = ideaButton.dataset.fillTitle;
  });
}

// A rejection needs a reason: say so next to the button instead of loading an error page.
// (The server checks this too; this only saves a page load.)
const decisionForm = document.querySelector('[data-decision-form]');
if (decisionForm) {
  decisionForm.addEventListener('submit', (event) => {
    const rejecting = event.submitter && event.submitter.value === 'rejected';
    const tickedReason = decisionForm.querySelector('input[name=reasons]:checked');
    if (rejecting && !tickedReason) {
      event.preventDefault();
      const reasonError = decisionForm.querySelector('[data-reason-error]');
      reasonError.hidden = false;
      // On a phone the Reject button is far from the reasons, so bring them into view.
      decisionForm.querySelector('.reasons').scrollIntoView({block: 'center'});
    }
  });
}

// Clip page shortcuts: J opens the next clip, K the previous one (not while typing).
document.addEventListener('keydown', event => {
  if (event.target.closest('input, textarea, select') || event.metaKey || event.ctrlKey || event.altKey) return;
  const link = document.querySelector(`[data-key="${CSS.escape(event.key.toLowerCase())}"]`);
  if (link) link.click();
});
// Keep the open clip visible in the queue beside the player.
document.querySelector('.review-queue [aria-current]')?.scrollIntoView({block: 'nearest'});

// Timing: "earlier / later" buttons, "where the video is paused" buttons and the new length.
const recutForm = document.querySelector('[data-recut-form]');
if (recutForm) {
  const timeBoxes = {
    start: recutForm.querySelector('#clip-start'),
    end: recutForm.querySelector('#clip-end'),
  };
  const lengthText = recutForm.querySelector('[data-clip-length]');
  const footageSeconds = Number(recutForm.dataset.sourceSeconds);

  function showNewLength() {
    // Write "New length: 41.8 seconds." under the two time boxes.
    const seconds = Number(timeBoxes.end.value) - Number(timeBoxes.start.value);
    lengthText.textContent = seconds > 0 ? `New length: ${seconds.toFixed(1)} seconds.` : 'The end must come after the start.';
  }

  function setTime(edge, seconds) {
    // Keep the time inside the saved footage and round it to hundredths of a second.
    const inside = Math.min(Math.max(seconds, 0), footageSeconds);
    timeBoxes[edge].value = Math.round(inside * 100) / 100;
    showNewLength();
  }

  for (const button of recutForm.querySelectorAll('[data-nudge]')) {
    button.addEventListener('click', () => {
      const edge = button.dataset.nudge;
      setTime(edge, Number(timeBoxes[edge].value) + Number(button.dataset.seconds));
    });
  }
  for (const button of recutForm.querySelectorAll('[data-from-player]')) {
    button.addEventListener('click', () => {
      // The finished clip starts playerOffset seconds into the saved footage.
      const player = document.querySelector('#clip-player');
      if (player) setTime(button.dataset.fromPlayer, Number(recutForm.dataset.playerOffset) + player.currentTime);
    });
  }
  timeBoxes.start.addEventListener('input', showNewLength);
  timeBoxes.end.addEventListener('input', showNewLength);
  showNewLength();
}

// Let phone users open the full navigation without pushing every page down on load.
const menuToggle = document.querySelector('.menu-toggle');
if (menuToggle) {
  const navigation = document.getElementById('navigation');
  menuToggle.addEventListener('click', () => {
    const open = navigation.classList.toggle('is-open');
    menuToggle.setAttribute('aria-expanded', String(open));
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && navigation.classList.contains('is-open')) {
      navigation.classList.remove('is-open');
      menuToggle.setAttribute('aria-expanded', 'false');
      menuToggle.focus();
    }
  });
}

// Keep recording durations readable without sending a request every second.
const recordingTimers = document.querySelectorAll('[data-start]');
function showRecordingTime() {
  // Display hours and minutes since the capture started, using the browser clock.
  for (const timer of recordingTimers) {
    const minutes = Math.max(0, Math.floor((Date.now() / 1000 - Number(timer.dataset.start)) / 60));
    timer.textContent = minutes < 60 ? minutes + 'm' : Math.floor(minutes / 60) + 'h ' + (minutes % 60) + 'm';
  }
}
if (recordingTimers.length) {
  showRecordingTime();
  setInterval(showRecordingTime, 30000);
}
for (const time of document.querySelectorAll('.row time')) {
  const date = new Date(time.dateTime);
  if (Number.isFinite(date.getTime())) {
    time.textContent = date.toLocaleString(undefined, {month:'short', day:'numeric', hour:'numeric', minute:'2-digit'});
  }
}

// Confirm the exact saved destinations before a queue or detail action sends a clip.
for (const button of document.querySelectorAll('[data-post-targets]')) {
  button.addEventListener('click', event => {
    if (!window.confirm('Post the saved clip to ' + button.dataset.postTargets +
        '? It may go public immediately. TikTok requires posting from the inbox.')) {
      event.preventDefault();
    }
  });
}

// Submit a re-cut in place, show its progress, then reopen the same clip editor.
if (recutForm) {
  recutForm.addEventListener('submit', async event => {
    event.preventDefault();
    const button = recutForm.querySelector('button[type="submit"], button:not([type])');
    const progress = document.createElement('div');
    progress.className = 'recut-progress';
    progress.setAttribute('role', 'status');
    progress.setAttribute('aria-live', 'polite');
    progress.innerHTML = '<strong>Preparing your new clip</strong><progress max="100" value="0"></progress><span>Starting render…</span>';
    recutForm.replaceWith(progress);
    if (button) button.disabled = true;
    try {
      const response = await fetch(recutForm.action, {method: 'POST', body: new FormData(recutForm),
        headers: {'Accept': 'text/html'}, cache: 'no-store'});
      const match = response.url.match(/\/jobs\/([a-f0-9]+)/i);
      if (!response.ok || !match) {
        const page = await response.text();
        const message = page.match(/<div class="alert"[^>]*>([\s\S]*?)<\/div>/i);
        throw new Error(message ? message[1].replace(/<[^>]*>/g, '').trim() : 'Could not start the re-cut. Reload and try again.');
      }
      await followRecut(match[1], progress);
    } catch (error) {
      progress.innerHTML = '<strong>Re-cut did not start</strong><span></span><a class="btn" href="' +
        location.pathname + '#recut-editor">Return to the clip editor</a>';
      progress.querySelector('span').textContent = error.message || 'Connection interrupted.';
    }
  });
}

async function followRecut(jobId, panel) {
  // Poll one render job and return to the editor after its output is saved.
  const bar = panel.querySelector('progress');
  const message = panel.querySelector('span');
  const heading = panel.querySelector('strong');
  let attempts = 0;
  let lastProgress = -1;
  let lastProgressAt = Date.now();
  while (attempts < 480) {
    attempts += 1;
    try {
      const response = await fetch('/jobs/' + jobId + '/status', {cache: 'no-store'});
      if (!response.ok) throw new Error('Job status unavailable.');
      const job = await response.json();
      const reportedProgress = Number(job.progress) || 0;
      if (reportedProgress !== lastProgress) {
        lastProgress = reportedProgress;
        lastProgressAt = Date.now();
        bar.value = reportedProgress;
        bar.classList.remove('is-indeterminate');
        message.textContent = Math.round(reportedProgress) + '% complete';
      } else if (Date.now() - lastProgressAt > 8000) {
        // FFmpeg has no intermediate percentage. Show motion without inventing a number.
        bar.removeAttribute('value');
        bar.classList.add('is-indeterminate');
        message.textContent = 'Still rendering. This stage does not report a percentage.';
      }
      heading.textContent = job.stage || 'Re-cutting your clip';
      if (job.status === 'succeeded') {
        heading.textContent = 'Your re-cut is ready';
        message.textContent = 'Opening the updated clip…';
        location.assign(location.pathname + '#recut-editor');
        return;
      }
      if (['failed', 'interrupted'].includes(job.status)) {
        throw new Error(job.stage || 'The re-cut stopped. Open the clip to retry.');
      }
    } catch (error) {
      if (attempts >= 480) {
        heading.textContent = 'Still processing';
        message.textContent = 'Open the clip editor to check the saved job.';
        return;
      }
      if (error.message !== 'Job status unavailable.') {
        heading.textContent = 'Re-cut needs attention';
        message.textContent = error.message;
        panel.insertAdjacentHTML('beforeend', '<a class="btn" href="' + location.pathname + '#recut-editor">Return to clip</a>');
        return;
      }
      message.textContent = 'Connection interrupted. Checking again…';
    }
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
}
