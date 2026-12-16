import { readFileSync, writeFileSync } from 'node:fs'

// Apply against the bundle built from the fixed Potree tag. Fail the build if
// any upstream hook moves, so alpha cannot silently become opaque.
const file = process.argv[2]
let bundle = readFileSync(file, 'utf8')
function replace(anchor, replacement, expected = 1) {
  const matches = bundle.match(anchor)?.length ?? 0
  if (matches !== expected) throw new Error(`Potree hook ${anchor}: expected ${expected}, found ${matches}`)
  bundle = bundle.replace(anchor, replacement)
}

replace(/attribute float aExtra;/g, `$&
#if defined(lanelet_point_alpha)
attribute float sourceAlpha;
uniform float uLaneletAlphaScale;
#endif`)
replace(/^varying vec3\tvColor;$/gm, `$&
#if defined(lanelet_point_alpha)
varying float vLaneletAlpha;
#endif`, 2)
replace(/(Shaders\["pointcloud\.vs"\][\s\S]*?void main\(\)\s*\{)/g, `$1
  #if defined(lanelet_point_alpha)
    vLaneletAlpha = clamp(sourceAlpha / uLaneletAlphaScale, 0.0, 1.0);
  #endif`)
replace(/(^\s*#if defined color_type_indices\s*\n\s*gl_FragColor = vec4\(color, uPCIndex \/ 255\.0\);)/gm, `
  #if defined(lanelet_point_alpha)
    if (vLaneletAlpha <= 0.0) discard;
  #endif
$1`)
replace(/gl_FragColor = vec4\(color, uOpacity\);/g, `
    #if defined(lanelet_point_alpha)
      gl_FragColor = vec4(color, uOpacity * vLaneletAlpha);
    #else
      gl_FragColor = vec4(color, uOpacity);
    #endif`)
replace(/w = pow\(w, uIntensity_gbc\.x\);/g, 'w = pow(clamp(w, 0.0, 1.0), uIntensity_gbc.x);')
replace(/(float w = \(aExtra \+ uExtraOffset\) \* uExtraScale;\s*)w = clamp\(w, 0\.0, 1\.0\);/g,
  '$1w = pow(clamp(w, 0.0, 1.0), uIntensity_gbc.x);')
// Reserve the all-zero RGB value for empty pixels. Index zero of the first
// node is otherwise indistinguishable from the cleared pick framebuffer.
replace(/color = indices\.rgb;/g, `vec3 indexBytes = floor(indices.rgb * 255.0 + 0.5);
    float pickedIndex = dot(indexBytes, vec3(1.0, 256.0, 65536.0)) + 1.0;
    color = mod(floor(pickedIndex / vec3(1.0, 256.0, 65536.0)), 256.0) / 255.0;`)
replace(/let pIndex = ibuffer\[offset\];/g, 'let pIndex = ibuffer[offset] - 1;', 2)
replace(/!\(pcIndex === 0 && pIndex === 0\) && \(pcIndex !== undefined\) && \(pIndex !== undefined\)/g,
  'pcIndex !== undefined && pIndex >= 0', 2)

replace(/"aExtra":\s*\{name: "aExtra", location: 11\},/g,
  '$&\n\t\t"source_alpha": {name: "sourceAlpha", location: 12},')
replace(/(renderOctree\(octree, nodes, camera, target, params = \{\}\)\{\s+let gl = this\.gl;\s+let material = params\.material \? params\.material : octree\.material;)/g,
  '$1\n\t\t\tconst laneletAlpha = octree.laneletAlphaScale ?? 0;')
replace(/(\x60#define num_clippolygons \$\{numClipPolygons\}\x60,\s*\];)/g,
  '$1\n\t\t\t\t\tif (laneletAlpha) defines.push("#define lanelet_point_alpha");')
replace(/if \(transparent\)\{\s*gl\.enable\(gl\.BLEND\);/g, `if ((laneletAlpha || material.opacity < 1) && material.activeAttributeName !== "indices") {
        gl.enable(gl.BLEND);
        gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.enable(gl.DEPTH_TEST);
        gl.depthMask(true);
      } else if (transparent) {
        gl.enable(gl.BLEND);`)
replace(/shader.setUniform1f\("uOpacity", material.opacity\);/g,
  '$&\n\t\t\t\tif (laneletAlpha) shader.setUniform1f("uLaneletAlphaScale", laneletAlpha);')
replace(/(const bufferAttribute = new BufferAttribute\(new Float32Array\(buffer\), 1\);\s+let batchAttribute = buffers\[property\]\.attribute;\s+bufferAttribute\.potree = \{)/g,
  (match) => match.replace('new Float32Array(buffer)', 'property === "source_alpha"\n\t\t\t\t\t\t\t\t? Float32Array.from(buffers[property].preciseBuffer) : new Float32Array(buffer)'))

// Both the visible octree and the index pick pass render through renderOctree.
// Keep the filter on the octree so alternate pass materials share the same Z limits.
replace(/uniform vec2 uFilterGPSTimeClipRange;/g, `$&
#if defined(lanelet_elevation_filter)
uniform vec2 uLaneletElevationRange;
#endif`)
replace(/void doClipping\(\)\{/g, `$&
  #if defined(lanelet_elevation_filter)
    float elevation = (modelMatrix * vec4(position, 1.0)).z;
    if (elevation < uLaneletElevationRange.x || elevation > uLaneletElevationRange.y) {
      gl_Position = vec4(100.0, 100.0, 100.0, 0.0);
      return;
    }
  #endif`)
replace(/const laneletAlpha = octree\.laneletAlphaScale \?\? 0;/g,
  '$&\n\t\t\tconst elevationFilter = octree.laneletElevationFilter;')
replace(/if \(laneletAlpha\) defines\.push\("#define lanelet_point_alpha"\);/g,
  '$&\n\t\t\t\t\tif (elevationFilter) defines.push("#define lanelet_elevation_filter");')
replace(/if \(laneletAlpha\) shader\.setUniform1f\("uLaneletAlphaScale", laneletAlpha\);/g,
  '$&\n\t\t\t\tif (elevationFilter) shader.setUniform2f("uLaneletElevationRange", elevationFilter);')

writeFileSync(file, bundle)
