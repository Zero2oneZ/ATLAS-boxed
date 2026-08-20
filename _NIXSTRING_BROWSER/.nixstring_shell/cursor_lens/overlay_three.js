// cursor_lens/overlay_three.js — Three.js background for the power mouse overlay.
// Renders behind the 2D canvas: a swirling particle field + reactive glow ring.
// Lightweight: 600 particles, no shadows, additive blending.

(() => {
  'use strict';

  function boot() {
    const overlay = document.getElementById('atlas-cursor-overlay');
    const canvas2d = document.getElementById('atlas-cursor-canvas');
    if (!overlay || !canvas2d || typeof THREE === 'undefined') {
      setTimeout(boot, 120);
      return;
    }

    // Three.js canvas behind the 2D canvas
    const canvas = document.createElement('canvas');
    canvas.id = 'atlas-cursor-three';
    canvas.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;z-index:-1;pointer-events:none;';
    overlay.insertBefore(canvas, canvas2d);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(75, window.innerWidth / window.innerHeight, 0.1, 1000);
    camera.position.z = 30;

    const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: false });
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));

    // ── Particle field ──
    const COUNT = 600;
    const positions = new Float32Array(COUNT * 3);
    const vels = [];
    for (let i = 0; i < COUNT; i++) {
      positions[i*3]   = (Math.random() - 0.5) * 60;
      positions[i*3+1] = (Math.random() - 0.5) * 60;
      positions[i*3+2] = (Math.random() - 0.5) * 40;
      vels.push({ x: (Math.random()-0.5)*0.015, y: (Math.random()-0.5)*0.015, z: (Math.random()-0.5)*0.015 });
    }
    const pGeo = new THREE.BufferGeometry();
    pGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    const pMat = new THREE.PointsMaterial({
      color: 0x00ffcc,
      size: 0.45,
      transparent: true,
      opacity: 0.35,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const particles = new THREE.Points(pGeo, pMat);
    scene.add(particles);

    // ── Reactive glow ring ──
    const ringGeo = new THREE.RingGeometry(3.8, 4.2, 96);
    const ringMat = new THREE.MeshBasicMaterial({
      color: 0x00ffcc,
      transparent: true,
      opacity: 0,
      side: THREE.DoubleSide,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    scene.add(ring);

    // ── Mouse + state ──
    let mouse = { x: 0, y: 0 };
    let targetRingScale = 0, curRingScale = 0;
    let activeColor = 0x00ffcc;

    overlay.addEventListener('mousemove', (e) => {
      mouse.x = (e.clientX / window.innerWidth) * 2 - 1;
      mouse.y = -(e.clientY / window.innerHeight) * 2 + 1;
    });

    // Observe overlay active state
    const obs = new MutationObserver(() => {
      const on = overlay.classList.contains('active');
      targetRingScale = on ? 2.8 : 0;
      pMat.opacity = on ? 0.75 : 0.25;
    });
    obs.observe(overlay, { attributes: true, attributeFilter: ['class'] });

    // Hook into tool color changes from overlay.js via a global channel
    window.__cursorLensSetColor = (hexStr) => {
      try {
        const c = new THREE.Color(hexStr);
        activeColor = c.getHex();
        pMat.color.setHex(activeColor);
        ringMat.color.setHex(activeColor);
      } catch (e) {}
    };

    let running = true, frame = 0;
    function animate() {
      if (!running) return;
      requestAnimationFrame(animate);
      frame++;

      const arr = pGeo.attributes.position.array;
      for (let i = 0; i < COUNT; i++) {
        const px = arr[i*3], py = arr[i*3+1];
        const dist = Math.sqrt(px*px + py*py);
        const swirl = dist < 12 ? 0.012 : 0.004;
        const angle = Math.atan2(py, px) + swirl;
        const radius = dist * 0.9994 + 0.015;
        arr[i*3]   = Math.cos(angle) * radius + vels[i].x;
        arr[i*3+1] = Math.sin(angle) * radius + vels[i].y;
        arr[i*3+2] += vels[i].z;
        if (arr[i*3] > 30) arr[i*3] = -30; else if (arr[i*3] < -30) arr[i*3] = 30;
        if (arr[i*3+1] > 30) arr[i*3+1] = -30; else if (arr[i*3+1] < -30) arr[i*3+1] = 30;
      }
      pGeo.attributes.position.needsUpdate = true;

      curRingScale += (targetRingScale - curRingScale) * 0.07;
      ring.scale.set(curRingScale, curRingScale, 1);
      ringMat.opacity = curRingScale * 0.14;
      ring.rotation.z += 0.006;
      ring.position.x = mouse.x * 12;
      ring.position.y = mouse.y * 12;

      camera.position.x += (mouse.x * 3 - camera.position.x) * 0.02;
      camera.position.y += (mouse.y * 3 - camera.position.y) * 0.02;
      camera.lookAt(0, 0, 0);

      renderer.render(scene, camera);
    }
    animate();

    window.addEventListener('resize', () => {
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    });

    console.log('[cursor_lens/overlay_three.js] Three.js background active · particles=' + COUNT);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
