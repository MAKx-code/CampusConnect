/**
 * CampusConnect — landing/scene.js
 *
 * Three.js network visualisation for the hero section.
 * GSAP + ScrollTrigger is used for section-reveal animations.
 *
 * Graceful degradation:
 *  - prefers-reduced-motion: canvas is hidden via CSS; this script
 *    checks the media query and skips heavy animation.
 *  - No WebGL: Three.js falls back silently; the inline SVG in the
 *    template remains visible as the static fallback.
 */

(function () {
  'use strict';

  /* ------------------------------------------------------------------ */
  /*  Reduced-motion guard                                                */
  /* ------------------------------------------------------------------ */
  var prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ------------------------------------------------------------------ */
  /*  Three.js network scene                                              */
  /* ------------------------------------------------------------------ */
  function initNetworkScene() {
    var canvas = document.getElementById('hero-canvas');
    if (!canvas) return;
    if (prefersReduced) return;
    if (typeof THREE === 'undefined') return;

    var W = canvas.offsetWidth  || window.innerWidth;
    var H = canvas.offsetHeight || window.innerHeight;

    var renderer = new THREE.WebGLRenderer({ canvas: canvas, alpha: true, antialias: true });
    renderer.setSize(W, H);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setClearColor(0x000000, 0);

    var scene  = new THREE.Scene();
    var camera = new THREE.PerspectiveCamera(60, W / H, 0.1, 1000);
    camera.position.z = 28;

    /* ---- Node geometry ---- */
    var NODE_COUNT  = 42;
    var SPREAD      = 18;
    var EDGE_DIST   = 7;
    var ACCENT_HEX  = 0x10b981;
    var MUTED_HEX   = 0x2a3347;

    var nodePositions = [];
    var nodeMeshes    = [];

    var sphereGeo = new THREE.SphereGeometry(0.18, 8, 8);

    for (var i = 0; i < NODE_COUNT; i++) {
      var pos = new THREE.Vector3(
        (Math.random() - 0.5) * SPREAD * 2,
        (Math.random() - 0.5) * SPREAD,
        (Math.random() - 0.5) * 6
      );
      nodePositions.push(pos);

      var mat  = new THREE.MeshBasicMaterial({ color: ACCENT_HEX, transparent: true, opacity: 0.85 });
      var mesh = new THREE.Mesh(sphereGeo, mat);
      mesh.position.copy(pos);
      scene.add(mesh);
      nodeMeshes.push(mesh);
    }

    /* ---- Edge geometry (line segments) ---- */
    var edgePoints = [];
    for (var a = 0; a < NODE_COUNT; a++) {
      for (var b = a + 1; b < NODE_COUNT; b++) {
        if (nodePositions[a].distanceTo(nodePositions[b]) < EDGE_DIST) {
          edgePoints.push(nodePositions[a].clone());
          edgePoints.push(nodePositions[b].clone());
        }
      }
    }

    var lineGeo = new THREE.BufferGeometry().setFromPoints(edgePoints);
    var lineMat = new THREE.LineBasicMaterial({ color: MUTED_HEX, transparent: true, opacity: 0.4 });
    var lines   = new THREE.LineSegments(lineGeo, lineMat);
    scene.add(lines);

    /* ---- Pulse ring at centre ---- */
    var ringGeo  = new THREE.RingGeometry(0.6, 0.8, 32);
    var ringMat  = new THREE.MeshBasicMaterial({ color: ACCENT_HEX, transparent: true, opacity: 0.3, side: THREE.DoubleSide });
    var ring     = new THREE.Mesh(ringGeo, ringMat);
    scene.add(ring);

    /* ---- Animation loop ---- */
    var clock = new THREE.Clock();

    function animate() {
      var t = clock.getElapsedTime();

      // Slow orbital rotation
      scene.rotation.y = t * 0.04;
      scene.rotation.x = Math.sin(t * 0.02) * 0.08;

      // Node pulse
      nodeMeshes.forEach(function (mesh, idx) {
        var scale = 1 + Math.sin(t * 1.5 + idx * 0.7) * 0.12;
        mesh.scale.setScalar(scale);
        mesh.material.opacity = 0.5 + Math.sin(t * 1.2 + idx) * 0.35;
      });

      // Ring pulse
      var rs = 1 + Math.sin(t * 2) * 0.3;
      ring.scale.setScalar(rs);
      ring.material.opacity = (0.15 + Math.sin(t * 2) * 0.12);

      renderer.render(scene, camera);
      requestAnimationFrame(animate);
    }

    animate();

    /* ---- Resize handler ---- */
    window.addEventListener('resize', function () {
      var nW = canvas.offsetWidth  || window.innerWidth;
      var nH = canvas.offsetHeight || window.innerHeight;
      camera.aspect = nW / nH;
      camera.updateProjectionMatrix();
      renderer.setSize(nW, nH);
    }, { passive: true });
  }

  /* ------------------------------------------------------------------ */
  /*  GSAP ScrollTrigger reveal animations                               */
  /* ------------------------------------------------------------------ */
  function initScrollAnimations() {
    if (prefersReduced) return;
    if (typeof gsap === 'undefined' || typeof ScrollTrigger === 'undefined') return;

    gsap.registerPlugin(ScrollTrigger);

    /* Hero entrance */
    gsap.from('.hero__text .badge', {
      opacity: 0, y: 20, duration: 0.6, ease: 'power2.out', delay: 0.2
    });
    gsap.from('.hero__heading', {
      opacity: 0, y: 30, duration: 0.8, ease: 'power2.out', delay: 0.35
    });
    gsap.from('.hero__subheading', {
      opacity: 0, y: 20, duration: 0.7, ease: 'power2.out', delay: 0.55
    });
    gsap.from('.hero__actions', {
      opacity: 0, y: 20, duration: 0.6, ease: 'power2.out', delay: 0.7
    });
    gsap.from('.hero__stats', {
      opacity: 0, y: 15, duration: 0.6, ease: 'power2.out', delay: 0.85
    });

    /* Feature cards stagger */
    gsap.utils.toArray('.feature-card').forEach(function (card, i) {
      gsap.from(card, {
        scrollTrigger: {
          trigger: card,
          start: 'top 85%',
          toggleActions: 'play none none none'
        },
        opacity: 0,
        y: 40,
        duration: 0.65,
        ease: 'power2.out',
        delay: i * 0.08
      });
    });

    /* Step cards stagger */
    gsap.utils.toArray('.step-card').forEach(function (card, i) {
      gsap.from(card, {
        scrollTrigger: {
          trigger: card,
          start: 'top 88%',
          toggleActions: 'play none none none'
        },
        opacity: 0,
        y: 30,
        duration: 0.55,
        ease: 'power2.out',
        delay: i * 0.1
      });
    });

    /* About section */
    gsap.from('#about .section__eyebrow, #about .section__title', {
      scrollTrigger: {
        trigger: '#about',
        start: 'top 80%',
        toggleActions: 'play none none none'
      },
      opacity: 0,
      y: 25,
      duration: 0.7,
      ease: 'power2.out',
      stagger: 0.12
    });

    /* CTA */
    gsap.from('.cta-section__inner', {
      scrollTrigger: {
        trigger: '.cta-section',
        start: 'top 80%',
        toggleActions: 'play none none none'
      },
      opacity: 0,
      scale: 0.97,
      duration: 0.7,
      ease: 'power2.out'
    });
  }

  /* ------------------------------------------------------------------ */
  /*  Init — wait for all deferred scripts to load                       */
  /* ------------------------------------------------------------------ */
  function init() {
    initNetworkScene();
    initScrollAnimations();
  }

  // Scripts are deferred; DOM is ready by the time this runs.
  // However Three.js / GSAP might still be loading — wait for window.load.
  if (document.readyState === 'complete') {
    init();
  } else {
    window.addEventListener('load', init);
  }

})();
