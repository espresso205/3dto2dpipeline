import * as THREE from "./vendor/three.module.js";

export function viewModel(host, data, onPick, linked = false) {
  const canvas = document.createElement("canvas");
  canvas.setAttribute("aria-label", "三维 STEP 预览。拖动旋转，滚轮缩放，单击选择面");
  host.prepend(canvas);
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.localClippingEnabled = true;
  const scene = new THREE.Scene(),
    assembly = new THREE.Group();
  scene.add(assembly, new THREE.HemisphereLight(0xf7ffff, 0x74858b, 2.1));
  const light = new THREE.DirectionalLight(0xffffff, 2.4);
  light.position.set(-1, -2, 4);
  scene.add(light);
  const faces = [],
    materials = [],
    plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  for (const face of data.faces) {
    if (!face.t.length) continue;
    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.Float32BufferAttribute(face.v, 3));
    geom.setIndex(face.t);
    geom.computeVertexNormals();
    const paint = new THREE.MeshStandardMaterial({
      color: 0x82979f,
      roughness: 0.72,
      metalness: 0.22,
      side: THREE.DoubleSide,
    });
    const object = new THREE.Mesh(geom, paint);
    object.userData.id = face.id;
    object.userData.keys = linked ? face.source_faces || [] : [face.id];
    faces.push(object);
    materials.push(paint);
    assembly.add(object);
    const edges = new THREE.EdgesGeometry(geom, 24);
    const ink = new THREE.LineBasicMaterial({ color: 0x324f58, transparent: true, opacity: 0.7 });
    object.userData.ink = ink;
    materials.push(ink);
    assembly.add(new THREE.LineSegments(edges, ink));
  }
  const box = new THREE.Box3().setFromObject(assembly);
  const center = box.getCenter(new THREE.Vector3()),
    size = box.getSize(new THREE.Vector3());
  const radius = Math.max(size.length() / 2, 0.01);
  const pivot = center.clone();
  let focused = false;
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.001 * radius, 20 * radius);
  camera.up.set(0, 0, 1);
  let azimuth = -2.48,
    elevation = 0.52,
    zoom = 1,
    cutting = false;
  function render() {
    const w = host.clientWidth,
      h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    const half = ((radius * 1.08) / zoom) * Math.max(1, h / w);
    camera.left = (-half * w) / h;
    camera.right = -camera.left;
    camera.top = half;
    camera.bottom = -half;
    camera.position
      .set(
        Math.cos(azimuth) * Math.cos(elevation),
        Math.sin(azimuth) * Math.cos(elevation),
        Math.sin(elevation),
      )
      .multiplyScalar(4 * radius)
      .add(pivot);
    camera.lookAt(pivot);
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
  }
  let drag = null;
  canvas.onpointerdown = (e) => {
    drag = { x: e.clientX, y: e.clientY, azimuth, elevation, moved: false };
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove = (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    drag.moved ||= Math.abs(dx) + Math.abs(dy) > 3;
    azimuth = drag.azimuth - dx * 0.012;
    elevation = Math.max(-1.45, Math.min(1.45, drag.elevation + dy * 0.012));
    render();
  };
  canvas.onpointerup = (e) => {
    if (drag && !drag.moved) {
      const r = canvas.getBoundingClientRect(),
        ray = new THREE.Raycaster();
      ray.setFromCamera(
        new THREE.Vector2(
          (2 * (e.clientX - r.left)) / r.width - 1,
          1 - (2 * (e.clientY - r.top)) / r.height,
        ),
        camera,
      );
      const hit = ray
        .intersectObjects(faces)
        .find((h) => !cutting || plane.distanceToPoint(h.point) >= 0);
      if (hit) onPick(linked ? hit.object.userData.keys : hit.object.userData.id);
      else if (linked) onPick([]);
    }
    drag = null;
  };
  canvas.onpointercancel = () => {
    drag = null;
  };
  canvas.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      zoom = Math.max(0.35, Math.min(linked ? 20 : 5, zoom * Math.exp(-e.deltaY * 0.001)));
      render();
    },
    { passive: false },
  );
  const ro = new ResizeObserver(render);
  ro.observe(host);
  render();
  return {
    highlight(ids, second = [], focus = false) {
      const main = new Set(ids), end = new Set(second);
      const activeBox = new THREE.Box3();
      for (const f of faces) {
        const active = f.userData.keys.some(k => main.has(k));
        const other = f.userData.keys.some(k => end.has(k));
        if (focus && (active || other)) activeBox.expandByObject(f);
        const dim = linked && ids.length > 0 && !active && !other;
        f.material.color.setHex(other ? 0xf18a25 : active ? 0x1285eb : 0x82979f);
        f.material.emissive.setHex(other ? 0x5a2400 : active ? 0x003159 : 0);
        f.material.transparent = dim;
        f.material.depthWrite = !dim;
        f.material.opacity = dim ? 0.14 : 1;
        f.userData.ink.opacity = dim ? 0.14 : 0.7;
      }
      if (focus && !activeBox.isEmpty()) {
        activeBox.getCenter(pivot);
        zoom = Math.min(14, Math.max(1, radius / activeBox.getSize(new THREE.Vector3()).length()));
        focused = true;
      } else if (focused) {
        focused = false;
        pivot.copy(center);
        zoom = 1;
      }
      canvas.dataset.selectedFaces = String(ids.length);
      render();
    },
    section(enabled, percent = 50) {
      cutting = enabled;
      plane.constant = -(box.min.y + (size.y * percent) / 100);
      for (const mat of materials) mat.clippingPlanes = enabled ? [plane] : [];
      render();
    },
    reset() {
      pivot.copy(center);
      focused = false;
      azimuth = -2.48;
      elevation = 0.52;
      zoom = 1;
      render();
    },
    front() {
      pivot.copy(center);
      focused = false;
      azimuth = -Math.PI / 2;
      elevation = 0;
      zoom = 1;
      render();
    },
    dispose() {
      ro.disconnect();
      assembly.traverse((x) => x.geometry?.dispose());
      materials.forEach((m) => m.dispose());
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    },
  };
}
