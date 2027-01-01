#!/usr/bin/env bash
# Optional build step only. The dashboard serves the committed module offline.
set -euo pipefail
out="$(cd "$(dirname "$0")" && pwd)/three.js"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
npm install --no-fund --no-audit three@0.170.0 esbuild@0.25.12
cat >entry.js <<'JS'
export { WebGLRenderer, Scene, PerspectiveCamera, Vector3, Group, Mesh,
  BoxGeometry, CylinderGeometry, MeshStandardMaterial, MeshBasicMaterial,
  HemisphereLight, DirectionalLight, GridHelper, Color, Raycaster, Vector2,
  PCFSoftShadowMap } from "three"
export { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js"
export { STLLoader } from "three/examples/jsm/loaders/STLLoader.js"
JS
node_modules/.bin/esbuild entry.js --bundle --minify --format=esm --legal-comments=none --outfile=vendor.js
{
  printf '/*! Three.js r170 · bundled with STLLoader and OrbitControls\n'
  cat node_modules/three/LICENSE
  printf '*/\n'
  cat vendor.js
} | sed -E 's/[[:blank:]]+$//' > "$out"
