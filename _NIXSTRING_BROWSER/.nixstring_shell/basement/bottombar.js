/**
 * basement/bottombar.js — status bar controller.
 *
 * Lives in the BASEMENT. Updates the bottombar from main-process events.
 * Does NOT render web content.
 */
(() => {
  const state = {
    smartChunks: 0,
    nixiStatus: 'idle',
    transformerCycle: 0,
    transformerPhase: false,
    fireworksOn: true,
    webglOn: true,
    inspectorOpen: false,
    zoom: 100,
  };

  function update() {
    const smartEl = document.getElementById('bb-smart');
    const nixiEl = document.getElementById('bb-nixi');
    const transEl = document.getElementById('bb-transformer');
    const orchEl = document.getElementById('bb-orch');
    if (smartEl) {
      smartEl.textContent = `🧠 ${state.smartChunks}`;
      smartEl.classList.toggle('active', state.smartChunks > 0);
    }
    if (nixiEl) {
      nixiEl.textContent = `🌀 ${state.nixiStatus}`;
      nixiEl.classList.toggle('active', state.nixiStatus !== 'idle');
    }
    if (transEl) {
      transEl.textContent = `⚙️ ${state.transformerCycle} ${state.transformerPhase ? 'T' : 'F'}`;
      transEl.classList.toggle('active', state.transformerCycle > 0);
    }
    if (orchEl) {
      orchEl.textContent = `∞ ${state.orchestratorTick || 0}`;
    }
  }

  window.addEventListener('basement:bb:smart', (e) => { state.smartChunks = e.detail?.chunks ?? state.smartChunks; update(); });
  window.addEventListener('basement:bb:nixi', (e) => { state.nixiStatus = e.detail?.status ?? state.nixiStatus; update(); });
  window.addEventListener('basement:bb:transformer', (e) => {
    state.transformerCycle = e.detail?.cycle ?? state.transformerCycle;
    state.transformerPhase = e.detail?.phase ?? state.transformerPhase;
    update();
  });
  window.addEventListener('basement:bb:orch', (e) => {
    state.orchestratorTick = e.detail?.tick ?? state.orchestratorTick;
    update();
  });

  window.basementBottomBar = {
    set: (patch) => { Object.assign(state, patch); update(); },
    state: () => ({ ...state }),
  };
})();
