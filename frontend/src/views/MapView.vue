<template>
  <div class="map-container">
    <WorkspaceToolbar :menus="workspaceMenus" @command="runWorkspaceCommand">
      <template #project><slot name="project" /></template>
      <template #status><slot name="status" /></template>
      <WorkspaceTools
        :snap-enabled="snapEnabled" :undo-disabled="undoDisabled" :redo-disabled="!canRedo || mapEditBusy || vertexEditing"
        :smooth-disabled="!canSmooth || mapEditBusy || vertexEditing"
        :connectivity-active="connectivityActive" :connectivity-disabled="!drawingManagerRef || !laneCount || connectivityChecking"
        :measure-active="sketchMode === 'measure'" :measure-disabled="!drawingManagerRef || mapEditBusy"
        :layers="referenceLayers" :visibility="layerVisibility" :grid-zoom="gridZoom" :mesh-ids="showMeshIds"
        :annotation-on-top="annotationOnTop" @layer="toggleLayer"
        :centerlines-disabled="mapEditBusy || !laneCount || vertexEditing || !!lineStringPanel?.isDrawingMode || !!sketchMode" @generate-centerlines="runCenterlineGeneration()"
        @snap="snapEnabled = $event" @undo="handleUndo" @redo="handleRedo" @smooth="showSmoothing" @connectivity="toggleConnectivity" @measure="toggleMeasurement"
        @grid-zoom="gridZoom = $event" @mesh-ids="showMeshIds = $event" @annotation-on-top="toggleAnnotationOnTop">
        <template #attributes>
          <PointCloudInspector v-if="activePointcloud" :key="activePointcloud.url" mode="attributes"
            :cloud="activePointcloud" v-bind="cloudInspectorSettings"
            @color="cloudColor = $event" @range="intensityRange = $event" />
          <small v-else>Load a point cloud first.</small>
        </template>
        <template #filters>
          <PointCloudInspector v-if="activePointcloud" :key="activePointcloud.url" mode="filters"
            :cloud="activePointcloud" v-bind="cloudInspectorSettings"
            @size="pointSize = $event" @opacity="cloudOpacity = $event" @gamma="cloudGamma = $event"
            @mapping="updateGroundLabels" @filter="groundFilter = $event" />
          <small v-else>Load a point cloud first.</small>
        </template>
      </WorkspaceTools>
    </WorkspaceToolbar>
    <MapExchangeDialog v-if="exchangeMode" :mode="exchangeMode" :clouds="pointclouds"
      :active-cloud="currentPointcloud" :has-draft="!!lineStringPanel?.pointCount || !!markingDraft || hasPolygonDraft || vertexChanged"
      @close="exchangeMode = null" @imported="afterMapImport" @trajectory="afterTrajectoryImport" />
    <ExportDialog v-if="exportFormat" :initial-format="exportFormat"
      @close="exportFormat = null" @origin-changed="loadReferenceLayers" />
    <el-dialog v-model="centerlineReportOpen" title="Centerline Generation Result" width="min(480px, 94vw)">
      <template v-if="centerlineReport">
        <p>Valid {{ centerlineReport.valid }} · Generated {{ centerlineReport.generated }} · Updated {{ centerlineReport.updated }}
          · Skipped {{ centerlineReport.skipped }} · Errors {{ centerlineReport.errors.length }}</p>
        <ul v-if="centerlineReport.errors.length" class="centerline-errors">
          <li v-for="failure in centerlineReport.errors" :key="failure.id">Lanelet #{{ failure.id }} · {{ failure.reason }}</li>
        </ul>
      </template>
    </el-dialog>
    <el-dialog v-model="helpOpen" :title="helpTitle" width="min(480px, 94vw)">
      <ul class="workspace-help">
        <li v-for="line in helpLines" :key="line">{{ line }}</li>
      </ul>
    </el-dialog>
    <el-dialog v-model="cloudImportOpen" title="Import PCD" width="min(620px, 94vw)" destroy-on-close>
      <FileManager mode="cloud" />
    </el-dialog>
    <el-dialog v-model="originOpen" title="Project Coordinates &amp; Origin" width="min(480px, 94vw)" destroy-on-close>
      <FileManager mode="origin" @origin-changed="loadReferenceLayers" />
    </el-dialog>
    <el-dialog v-model="snapOpen" title="Snap Settings" width="min(360px, 94vw)">
      <div class="snap-settings">
        <label>Snap Threshold (m)<el-input-number v-model="snapThreshold" :min="0.1" :step="0.1" size="small" /></label>
      </div>
    </el-dialog>

    <!-- Potree 3D Viewport -->
    <div ref="potreeContainer" class="potree-view">
      <div class="viewport-controls" role="toolbar" aria-label="Viewport Controls">
        <div class="viewport-group" role="group" aria-label="Projection">
          <button v-for="mode in viewModes" :key="mode" type="button" class="viewport-btn"
            :title="mode === '2D' ? '2D Top-Down View' : '3D Perspective View'" :aria-pressed="viewMode === mode"
            @click="switchViewMode(mode)">{{ mode }}</button>
        </div>
        <span class="viewport-divider" aria-hidden="true" />
        <div class="viewport-group" role="group" aria-label="Camera">
          <button type="button" class="viewport-btn" aria-label="Fit View" title="Fit View to Scene" @click="fitWorkspace">
            <el-icon aria-hidden="true"><FullScreen /></el-icon>
          </button>
          <button type="button" class="viewport-btn" aria-label="Focus Selected" title="Focus Selected Features"
            :disabled="!selectedAnnotations.length || !vectorsVisible" @click="focusSelectedFeatures">
            <el-icon aria-hidden="true"><Aim /></el-icon>
          </button>
        </div>
        <span class="viewport-divider" aria-hidden="true" />
        <div class="viewport-group" role="group" aria-label="Visibility">
          <button type="button" class="viewport-btn" aria-label="Toggle Point Cloud" :aria-pressed="!annotationOnlyMode"
            :title="annotationOnlyMode ? 'Show Point Cloud' : 'Hide Point Cloud'" @click="toggleLayer('pointcloud', annotationOnlyMode)">
            <el-icon aria-hidden="true"><MostlyCloudy /></el-icon>
          </button>
          <button type="button" class="viewport-btn" aria-label="Toggle Vectors" :aria-pressed="vectorsVisible"
            :title="vectorsVisible ? 'Hide Vectors' : 'Show Vectors'" @click="toggleVectors">
            <el-icon aria-hidden="true"><Connection /></el-icon>
          </button>
          <button type="button" class="viewport-btn" aria-label="Toggle Road Directions" :aria-pressed="showDirections"
            :title="showDirections ? 'Hide Road Directions' : 'Show Road Directions'" :disabled="!vectorsVisible" @click="toggleDirections">
            <el-icon aria-hidden="true"><Right /></el-icon>
          </button>
        </div>
      </div>
      <div v-if="connectivityActive && connectivitySummary" class="connectivity-legend" role="status" aria-label="Road Connectivity Status">
        <span class="conn-item conn-ok"><i class="conn-dot" />Connected ({{ connectivitySummary.connected }})</span>
        <span class="conn-item conn-bad"><i class="conn-dot" />Disconnected ({{ connectivitySummary.disconnected }})</span>
        <button type="button" class="conn-close" aria-label="Clear connectivity overlay" @click="clearConnectivity">Clear</button>
      </div>
      <aside v-if="sketchMode === 'measure'" class="measurement-overlay" aria-label="Horizontal Distance Measurement">
        <strong>Horizontal Distance</strong>
        <p v-if="!measurementDistances.length">Pick two or more points on the canvas</p>
        <template v-else>
          <output aria-live="polite">Total {{ measurementTotal.toFixed(3) }} m</output>
          <ol><li v-for="(distance, index) in measurementDistances" :key="index">{{ distance.toFixed(3) }} m</li></ol>
        </template>
        <div class="sketch-actions">
          <el-button size="small" :disabled="!sketchPoints.length" @click="sketch.undo">Undo Point</el-button>
          <el-button size="small" :disabled="!sketchPoints.length" @click="sketch.clearMeasurements">Clear</el-button>
          <el-button size="small" @click="finishSketch">Exit</el-button>
        </div>
      </aside>
      <div id="line-draft-target" class="line-draft-target">
        <div v-if="lineStringPanel?.isDrawingMode" class="line-draft" aria-label="Line Draft">
          <strong>{{ lineStringPanel.pointCount }} points added</strong>
          <div class="sketch-actions">
            <el-button size="small" type="primary" :disabled="lineStringPanel.pointCount < 2"
              @click="lineStringPanel.finish()">Finish</el-button>
            <el-button size="small" @click="lineStringPanel.cancel()">Cancel</el-button>
          </div>
          <small>Left-click to pick · Right-drag to pan · Enter to finish · Esc to cancel</small>
        </div>
        <div v-for="[id, failure] in lineSaveFailures" :key="id" class="line-save-error" role="alert">
          <span>{{ failure.message }}</span>
          <el-button size="small" :disabled="pendingLineSaves > 0" @click="retryLineSave(id)">Retry Save</el-button>
        </div>
      </div>
      <div v-if="initError || cloudLoadError" class="init-error" role="alert">
        <p>{{ initError || cloudLoadError }}</p>
        <p v-if="initError" style="font-size:11px;margin-top:4px">Press F12 to check the browser Console for details</p>
      </div>
    </div>

    <LineStringPanel ref="lineStringPanel" :filter-layer="activeLayer"
      @line-finished="onLineFinished" @line-deleted="onLineDeleted" @line-updated="onLineUpdated"
      @line-selected="onLineSelected" />

    <aside class="sidebar" aria-label="Drawing Tools">
      <nav class="drawing-tools" aria-label="Drawing Tools">
        <button v-for="tool in drawingTools" :key="tool.id" type="button" class="drawing-square"
          :aria-label="tool.label" :title="tool.id === 'select' ? 'Select (Shift+Click for multi-select)' : tool.label"
          :aria-pressed="drawingTool === tool.id" :disabled="!drawingManagerRef || pendingLineSaves > 0"
          @click="activateDrawingTool(tool.id)">
          <DrawingToolIcon :name="tool.id" />
        </button>
      </nav>
    </aside>

    <aside class="detail-panel" aria-label="Inspector">
      <header class="inspector-header">
        <h2>Inspector</h2>
        <nav class="inspector-tabs" aria-label="Inspector Tabs">
          <button v-for="page in inspectorPages" :key="page.id" v-show="page.id !== 'validation' || validationOpen"
            type="button" :aria-pressed="inspectorPage === page.id" @click="openInspectorPage(page.id)">
            {{ page.label }}
          </button>
        </nav>
      </header>
      <div ref="inspectorBody" class="inspector-body">
        <div v-show="inspectorPage === 'elements'" class="inspector-elements">
          <div class="point-selection">
            <button type="button" class="mode-toggle-btn" :aria-pressed="pointSelectionMode" :disabled="!drawingManagerRef || mapEditBusy"
              title="Toggle between vertex and object selection. Hold Shift for multi-select."
              @click="togglePointSelection">{{ pointSelectionMode ? 'Switch to Object Selection' : 'Select Vertices' }}</button>
            <small v-if="pointSelectionMode">Pick vertices on canvas · Shift to multi-select</small>
          </div>
          <section v-if="sketchMode === 'polygon'" class="polygon-tools" aria-label="Polygon Draft">
            <h3>Draw Polygon</h3>
            <template v-if="!polygonRing.length">
              <p>{{ sketchPoints.length }} vertices picked</p>
              <p v-if="sketchError" role="alert">{{ sketchError }}</p>
              <div class="sketch-actions">
                <el-button size="small" :disabled="!sketchPoints.length" @click="sketch.undo">Undo Vertex</el-button>
                <el-button type="primary" size="small" @click="sketch.complete">Close Polygon</el-button>
                <el-button size="small" @click="finishSketch">Cancel</el-button>
              </div>
            </template>
            <template v-else>
              <label>Area Type
                <select v-model="polygonKind" :disabled="featureInspector?.busy">
                  <option value="" disabled>Select area type</option>
                  <option v-for="kind in AREA_KINDS" :key="kind" :value="kind">{{ FEATURE_LABELS[kind] }}</option>
                </select>
              </label>
              <div class="sketch-actions">
                <el-button size="small" :disabled="featureInspector?.busy" @click="sketch.resume">Resume Drawing</el-button>
                <el-button size="small" :disabled="featureInspector?.busy" @click="finishSketch">Cancel</el-button>
              </div>
              <HdFeatureInspector v-if="polygonKind" :key="polygonKind" ref="featureInspector" :kind="polygonKind"
                :catalog="hdFeatures" :initial-ring="polygonRing" @close="finishSketch" @saved="onFeatureSaved" />
            </template>
          </section>
          <section v-if="selectedAnnotations.length > 1" class="multi-selection" aria-label="Multi-Selection Actions">
            <div class="selection-summary">
              <h3>{{ selectedAnnotations.length }} Selected</h3>
              <el-button link size="small" :disabled="laneletAction?.committing" @click="selectAnnotation(null)">Clear</el-button>
            </div>
            <ol>
              <li v-for="item in selectedAnnotations" :key="`${item.kind}:${item.id}`">
                {{ annotationLabels[item.kind] }} #{{ item.id }}
                <el-button link size="small" :disabled="laneletAction?.committing"
                  :aria-label="`Remove #${item.id}`" @click="clearIfSelected(item)">Remove</el-button>
              </li>
            </ol>
            <LaneletSelectionAction v-if="selectedBoundaryPair" ref="laneletAction" :key="selectedBoundaryPair.join(':')"
              :ids="selectedBoundaryPair" :blocked="mapEditBusy" :reason="boundaryPairReason"
              @created="laneletPanel?.addCreatedLanelet($event)" />
            <el-button v-if="selectedLanelets.length > 1 && !newFeatureKind" type="primary" size="small"
              @click="beginRoadGroupFromSelection">Create Road Group</el-button>
          </section>
          <el-dropdown v-if="contextFeatureActions.length && !activeFeatureKind && !sketchMode"
            class="context-feature-action" trigger="click" :disabled="mapEditBusy || vertexEditing"
            @command="openContextFeature">
            <el-button size="small">Create Feature <el-icon><ArrowDown /></el-icon></el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-for="item in contextFeatureActions" :key="item.kind" :command="item.kind">
                  {{ item.label }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <SelectionCommandPanel v-if="commandSelection.length" :selection="commandSelection"
            :available="selectionCommands" :busy="mapEditBusy || !!sketchMode || !!lineStringPanel?.isDrawingMode || vertexEditing"
            :error="selectionCommandError" @request="runSelectionCommand" />
            <section v-if="selectedAnnotation || markingDraft || activeFeatureKind" class="selected-object" aria-label="Selected Feature">
            <AnnotationInspector
              v-if="selectedAnnotation && !markingStep && !activeFeatureKind" :key="selectedAnnotation ? selectedAnnotation.kind + ':' + selectedAnnotation.id : 'empty'"
              :selected="selectedAnnotation" :detail="selectedDetail" :error="selectionError"
              :editing-vertices="vertexEditing" :point-id="selectedVertex?.pointId"
              @clear="selectAnnotation(null)" @focus-point="onDetailPoint"
            >
              <template #actions>
                <button v-if="selectedDetail" type="button" class="drawing-square" aria-label="Focus Feature"
                  title="Focus Feature" @click="focusPaths(selectedDetail.paths)"><el-icon><Aim /></el-icon></button>
                <button v-if="canSmooth" type="button" class="drawing-square" aria-label="Smooth Boundary"
                  title="Smooth Boundary" :disabled="mapEditBusy || vertexEditing" @click="showSmoothing"><el-icon><MagicStick /></el-icon></button>
              </template>
            </AnnotationInspector>
            <AnnotationInspector v-if="roadGroupDetail" :key="`road:${selectedHdFeature?.id}`"
              :selected="selectedAnnotation" :detail="roadGroupDetail" error=""
              @clear="selectAnnotation(null)" @focus-point="drawingManagerRef?.showSelectedPoint($event)">
              <template #actions>
                <button type="button" class="drawing-square" aria-label="Focus Feature" title="Focus Feature"
                  @click="focusPaths(roadGroupDetail.paths)"><el-icon><Aim /></el-icon></button>
              </template>
            </AnnotationInspector>
            <HdFeatureInspector ref="featureInspector" v-if="activeFeatureKind" :key="`${activeFeatureKind}:${selectedHdFeature?.id ?? 'new'}`"
              :kind="activeFeatureKind" :feature="selectedHdFeature" :catalog="hdFeatures" :initial-lanelet-ids="newFeatureLanelets"
              :initial-ring="newFeatureRing" :initial-boundary-ids="newFeatureBoundaries"
              @close="selectAnnotation(null)" @saved="onFeatureSaved" @removed="onFeatureRemoved"
            />
            <DirectionalMarkingInspector v-if="markingDraft" :marking="markingDraft"
              :ready="markingStep !== 'heading'" :saved="selectedAnnotation?.kind === 'directional-marking'"
              :busy="markingBusy" :error="markingError"
              @change="previewMarking" @save="saveMarking" @remove="removeMarking" @cancel="cancelMarking"
            />
            <div v-if="selectedAnnotation?.kind === 'lanelet' || selectedLaneletId !== null || (canEditVertices && !vertexEditing)"
              class="object-actions" role="group" aria-label="Object Actions">
              <el-button v-if="selectedAnnotation?.kind === 'lanelet'" size="small" :loading="reversingLanelet" :disabled="mapEditBusy || vertexEditing"
                @click="reverseLanelet">Reverse Direction</el-button>
              <el-button v-if="selectedLaneletId !== null" size="small" :disabled="mapEditBusy || vertexEditing"
                @click="openStopLine(selectedLaneletId)">Generate Stop Line</el-button>
              <el-button v-if="canEditVertices && !vertexEditing" size="small" :disabled="mapEditBusy"
                @click="beginVertexEditing">Edit Vertices</el-button>
            </div>
            <section v-if="vertexEditing" class="vertex-editor" aria-label="Vertex Editor">
              <template v-if="selectedVertex">
                <strong>Vertex #{{ selectedVertex.pointId }}</strong>
                <p v-if="vertexReferences">Linked LineStrings {{ vertexReferences.line_ids.map(id => '#' + id).join(', ') }}
                  <span v-if="vertexReferences.lanelet_ids.length"> · Lanelets {{ vertexReferences.lanelet_ids.map(id => '#' + id).join(', ') }}</span>
                </p>
                <div class="vertex-coordinates">
                  <label v-for="(axis, index) in ['X', 'Y', 'Z']" :key="axis">
                    {{ axis }} (m)
                    <input type="number" step="any" :value="vertexDraft[index] ?? ''" :disabled="vertexSaving"
                      @input="updateVertexCoordinate(index, $event)">
                  </label>
                </div>
              </template>
              <p v-else>Select a vertex on the canvas or in the coordinate list to drag and adjust XY.</p>
              <p v-if="vertexError" role="alert">{{ vertexError }}</p>
              <div class="sketch-actions">
                <el-button type="primary" size="small" :loading="vertexSaving"
                  :disabled="!vertexChanged || !vertexPosition || !vertexReferences" @click="vertex.confirm">Confirm Move</el-button>
                <el-button size="small" :disabled="vertexSaving" @click="vertex.cancel">Cancel</el-button>
                <el-button v-if="vertexError.includes('版本') || vertexError.toLowerCase().includes('version')" size="small" :disabled="vertexSaving"
                  @click="reloadVertexEditor">Reload</el-button>
              </div>
            </section>
            <BoundarySmoothingPanel v-if="canSmooth && selectedAnnotation && !vertexEditing"
              :key="selectedAnnotation.id" ref="smoothingPanel" :id="selectedAnnotation.id" @applied="onBoundaryGeometryEdited"
            />
            <LinePropertiesPanel v-if="!vertexEditing && selectedAnnotation?.kind === 'line' && selectedDetail &&
              !['directional_marking_outline', 'hd_feature_outline'].includes(selectedDetail.attrs.type)"
              :key="selectedAnnotation.id" :detail="selectedDetail" :busy="savingLineProperties"
              :error="linePropertiesError" @save="saveSelectedLineProperties" />
            <details v-if="selectedLaneletId !== null" class="speed-query">
              <summary>Effective Speed Limit</summary>
              <label>Station (m)<input v-model.number="speedStation" min="0" type="number" step="any"></label>
              <label>Direction<select v-model="speedDirection"><option value="forward">Forward</option><option value="backward">Backward</option></select></label>
              <el-button size="small" @click="querySpeed">Query Speed</el-button>
              <p v-if="speedResult">{{ speedResult }}</p>
            </details>
          </section>
          <section v-show="!sketchMode && selectedAnnotations.length < 2 && activeEditor === 'lanelet'" aria-label="Lanelet">
            <LaneletPanel ref="laneletPanel" :linestrings="linestringsForLanelet"
              @lanelet-created="onLaneletCreated" @lanelet-deleted="onLaneletDeleted" @lanelet-selected="onLaneletSelected"
              @lanelet-updated="onLaneletUpdated"
            />
          </section>
          <section v-show="!sketchMode && selectedAnnotations.length < 2 && activeEditor === 'directional-marking'" class="marking-tools" aria-label="Directional Markings">
            <el-button type="primary" size="small" :disabled="!drawingManagerRef || markingBusy" @click="beginMarking">
              Draw Directional Marking
            </el-button>
            <p v-if="markingStep === 'center'">Pick the marking center on the point cloud.</p>
            <p v-else-if="markingStep === 'heading'">Pick another point along the main heading.</p>
            <el-button v-if="markingStep" link size="small" @click="cancelMarking">Cancel Drawing</el-button>
            <details class="panel-fold object-list">
              <summary>Directional Markings ({{ markings.length }})</summary>
              <button v-for="item in markings" :key="item.id" type="button"
                :aria-pressed="selectedAnnotation?.kind === 'directional-marking' && selectedAnnotation.id === item.id"
                @click="selectAnnotation({ kind: 'directional-marking', id: item.id })">
                #{{ item.id }} {{ MARKING_DIRECTIONS[item.direction] }}
              </button>
            </details>
          </section>
          <section v-show="!sketchMode && selectedAnnotations.length < 2 && activeEditor === 'traffic-light'" aria-label="Traffic Lights">
            <TrafficLightPanel ref="trafficLightPanel"
              @traffic-light-created="onTrafficLightCreated" @traffic-light-deleted="onTrafficLightDeleted"
              @traffic-light-selected="id => selectAnnotation({ kind: 'traffic-light', id })"
              @traffic-light-state="onTrafficLightState"
            />
          </section>
          <section v-show="!sketchMode && selectedAnnotations.length < 2 && activeEditor === 'regulatory'" aria-label="Regulatory Elements">
            <RegulatoryPanel ref="regulatoryPanel"
              @regulatory-created="onRegulatoryCreated" @regulatory-deleted="onRegulatoryDeleted"
              @regulatory-updated="onRegulatoryUpdated"
              @regulatory-selected="id => selectAnnotation({ kind: 'regulatory', id })"
            />
          </section>
          <section v-show="!sketchMode && selectedAnnotations.length < 2 && activeEditor === 'hd-feature'" aria-label="Roads and Areas">
            <label class="feature-layer-select">Feature Layer
              <el-select v-model="featureLayer" size="small">
                <el-option v-for="(label, kind) in FEATURE_LABELS" :key="kind" :label="label" :value="kind" />
              </el-select>
            </label>
            <div class="marking-tools">
              <el-button size="small" type="primary" @click="beginFeature(featureLayer)">New {{ FEATURE_LABELS[featureLayer] }}</el-button>
              <details class="panel-fold object-list">
                <summary>{{ FEATURE_LABELS[featureLayer] }} List ({{ visibleFeatures.length }})</summary>
                <p v-if="!visibleFeatures.length">No features in this layer</p>
                <button v-for="item in visibleFeatures" :key="item.id" type="button"
                  :aria-pressed="selectedHdFeature?.id === item.id"
                  @click="selectAnnotation({ kind: 'hd-feature', id: item.id })">#{{ item.id }} {{ item.name || FEATURE_LABELS[item.kind] }}</button>
              </details>
            </div>
          </section>
          <div class="status-panel">
            <div class="status-row">
              <span>Point Cloud</span>
              <span>{{ currentPointcloud || 'Not loaded' }}</span>
            </div>
            <div class="status-row">
              <span>Coordinates</span>
              <span v-if="mousePos">{{ mousePos.x.toFixed(2) }}, {{ mousePos.y.toFixed(2) }}, {{ mousePos.z.toFixed(2) }}</span>
              <span v-else>—</span>
            </div>
            <div class="status-row">
              <span>LineStrings</span>
              <span>{{ lineIdMap.size }} saved</span>
            </div>
            <div class="status-row">
              <span>Lanelet</span>
              <span>{{ selectedLaneletId !== null ? `Selected #${selectedLaneletId}` : 'None' }}</span>
            </div>
          </div>

        </div>
        <section v-show="inspectorPage === 'layers'" aria-label="Layers">
          <MapLayerCatalog ref="layerCatalog" :layers="workspaceLayers" @toggle="toggleLayer" @activate="activateLayer" />
        </section>
        <section v-show="inspectorPage === 'validation'" class="validation-panel" aria-label="Map Validation">
            <div class="validation-toolbar">
              <el-button size="small" type="primary" @click="runTopologyValidation" :loading="topoValidating">
                Check Topology
              </el-button>
              <el-button size="small" type="primary" @click="runGeometryValidation" :loading="geoValidating">
                Check Geometry
              </el-button>
            </div>

            <!-- Topology Validation Results -->
            <div class="val-section">
              <div class="val-header">
                <span>Topology Check</span>
                <el-tag v-if="topoResult" size="small" :type="topoValid ? 'success' : 'danger'">
                  {{ topoValid ? 'Passed' : 'Issues Found' }}
                </el-tag>
              </div>
              <div v-if="topoResult && topoResult.length" class="issue-list">
                <button
                  v-for="issue in topoResult"
                  :key="issue.lanelet_id + issue.type + issue.message" type="button"
                  class="issue-item clickable"
                  @click="focusOnIssue(issue)"
                >
                  <el-tag size="small" :type="issueTagType(issue.type)">{{ issueTypeLabel(issue.type) }}</el-tag>
                  <span class="issue-msg">{{ issue.message }}</span>
                  <span v-if="issue.lanelet_id !== undefined && issue.lanelet_id !== null" class="issue-id">
                    #{{ issue.lanelet_id }}
                  </span>
                </button>
              </div>
              <el-empty v-else-if="topoResult" description="No issues" :image-size="32" />
              <div v-else class="val-empty">Not run yet</div>
            </div>

            <!-- Geometry Validation Results -->
            <div class="val-section">
              <div class="val-header">
                <span>Geometry Check</span>
                <el-tag v-if="geoResult" size="small" :type="geoValid ? 'success' : 'danger'">
                  {{ geoValid ? 'Passed' : 'Issues Found' }}
                </el-tag>
              </div>
              <div v-if="geoResult && geoResult.length" class="issue-list">
                <button
                  v-for="(issue, idx) in geoResult"
                  :key="'geo-' + idx"
                  class="issue-item clickable"
                  type="button"
                  @click="focusOnGeometryIssue(issue)"
                >
                  <el-tag size="small" :type="issueTagType(issue.type)">{{ issueTypeLabel(issue.type) }}</el-tag>
                  <span class="issue-msg">{{ issue.message }}</span>
                  <span v-if="issue.id !== undefined && issue.id !== null" class="issue-id">
                    #{{ issue.id }}
                  </span>
                </button>
              </div>
              <el-empty v-else-if="geoResult" description="No issues" :image-size="32" />
              <div v-else class="val-empty">Not run yet</div>
            </div>
        </section>
      </div>
    </aside>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, shallowRef, reactive, computed, provide, watch, nextTick, type Ref, markRaw } from 'vue'
import { version } from '../../package.json'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Aim, ArrowDown, Connection, FullScreen, MagicStick, MostlyCloudy, Right } from '@element-plus/icons-vue'
import LinePropertiesPanel from '../components/LinePropertiesPanel.vue'
import FileManager from '../components/FileManager.vue'
import LineStringPanel from '../components/LineStringPanel.vue'
import LaneletPanel from '../components/LaneletPanel.vue'
import LaneletSelectionAction from '../components/LaneletSelectionAction.vue'
import TrafficLightPanel from '../components/TrafficLightPanel.vue'
import RegulatoryPanel from '../components/RegulatoryPanel.vue'
import WorkspaceToolbar from '../components/WorkspaceToolbar.vue'
import DrawingToolIcon from '../components/DrawingToolIcon.vue'
import WorkspaceTools from '../components/WorkspaceTools.vue'
import SelectionCommandPanel from '../components/SelectionCommandPanel.vue'
import type { SelectionCommandRequest } from '../utils/selectionCommands'
import AnnotationInspector from '../components/AnnotationInspector.vue'
import PointCloudInspector from '../components/PointCloudInspector.vue'
import DirectionalMarkingInspector from '../components/DirectionalMarkingInspector.vue'
import BoundarySmoothingPanel from '../components/BoundarySmoothingPanel.vue'
import HdFeatureInspector from '../components/HdFeatureInspector.vue'
import MapLayerCatalog, { type WorkspaceLayer } from '../components/MapLayerCatalog.vue'
import ExportDialog from '../components/ExportDialog.vue'
import MapExchangeDialog, { type MapExchangeMode } from '../components/MapExchangeDialog.vue'
import { DrawingManager, LANELET_SUBTYPE_COLORS, type AnnotationSelection, type MousePos } from '../utils/DrawingManager'
import { annotationDetail, type AnnotationDetail } from '../utils/annotationDetail'
import { MARKING_DIRECTIONS, markingCorners } from '../utils/directionalMarking'
import { createViewModeController, type ViewMode } from '../utils/viewMode'
import { AREA_KINDS, FEATURE_LABELS, type FeatureKind, type FeatureRecord } from '../utils/hdFeatures'
import { ReferenceLayerScene, type ReferenceLayer } from '../utils/referenceLayerScene'
import { useVertexEditor } from '../utils/vertexEditor'
import { closePolygon } from '../utils/drawingGeometry'
import { useWorkspaceSketch } from '../utils/workspaceSketch'
import {
  applyCloudDisplay, classifyVisibleNodes, defaultCloudColor, groundClassifications,
  type CloudColor, type GroundFilter, type GroundLabels, type IntensityRange,
} from '../utils/pointCloudDisplay'
import {
  listPointclouds,
  createLinestring,
  deleteLinestring,
  saveMapAll,
  loadMapAll,
  getMapInfo,
  hasPendingProjectWrites,
  listLaneletsWithGeometry,
  listLinestrings,
  createDirectionalMarking,
  deleteDirectionalMarking,
  listDirectionalMarkings,
  updateDirectionalMarking,
  updateLanelet,
  getLanelet,
  getLinestring,
  getEffectiveSpeed,
  listHdFeatures,
  listReferenceLayers,
  downloadMapConfig,
  downloadMapImportBackup,
  getOrigin,
  updateLineProperties,
  generateCenterlines,
  getSelectionGeometry,
  getGeometryRevision,
  getAvailableSelectionCommands,
  executeSelectionCommand,
  restoreSelectionCommand,
  type SelectionGeometry,
  type BoundaryGeometryEdit,
  type CenterlineReport,
  type LaneletGeometry,
  type MapPosition,
  type VertexMove,
  type LineProperties,
  validateTopology,
  validateGeometry,
  type ExportFormat,
  type PointCloudItem,
  type TopologyIssue,
  type GeometryIssue,
  type DirectionalMarking,
  type DirectionalMarkingInput,
} from '../api'

const getPotree = () => (window as any).Potree
const getTHREE = () => {
  // potree.js 已在构建时打补丁,内部 THREE 暴露到 Potree.THREE
  // 这样应用代码与 Potree 使用同一个 THREE 实例,消除双实例兼容性问题
  const Potree = (window as any).Potree
  if (Potree?.THREE) return Potree.THREE
  if ((window as any).THREE) return (window as any).THREE
  return null
}

const potreeContainer = ref<HTMLDivElement>()
const props = defineProps<{ initialPointcloud: string }>()

const lineStringPanel = ref<InstanceType<typeof LineStringPanel>>()
const smoothingPanel = ref<InstanceType<typeof BoundarySmoothingPanel>>()
const laneletPanel = ref<InstanceType<typeof LaneletPanel>>()
const laneletAction = ref<InstanceType<typeof LaneletSelectionAction>>()
const trafficLightPanel = ref<InstanceType<typeof TrafficLightPanel>>()
const regulatoryPanel = ref<InstanceType<typeof RegulatoryPanel>>()
const featureInspector = ref<InstanceType<typeof HdFeatureInspector>>()
const layerCatalog = ref<InstanceType<typeof MapLayerCatalog>>()
const viewModes: ViewMode[] = ['2D', '3D']
const drawingTools = [
  { id: 'select', label: 'Select' },
  { id: 'polyline', label: 'Draw Polyline' },
  { id: 'curve', label: 'Draw Curve' },
  { id: 'polygon', label: 'Draw Polygon' },
] as const
type DrawingTool = typeof drawingTools[number]['id']
const drawingTool = ref<DrawingTool>('select')
const inspectorPages = [
  { id: 'elements', label: 'Elements' },
  { id: 'layers', label: 'Layers' },
  { id: 'validation', label: 'Validation' },
] as const
type InspectorPage = typeof inspectorPages[number]['id']
const inspectorPage = ref<InspectorPage>('elements')
const inspectorBody = ref<HTMLDivElement>()
const activeEditor = ref<AnnotationSelection['kind']>('line')
const activeLayer = ref('')
const layerVisibility = reactive<Record<string, boolean>>({})
const lineLayerIds = reactive(new Map<number, string[]>())
provide('lineLayerIds', lineLayerIds)
const laneCount = ref(0)
const lightCount = ref(0)
const referenceLayers = ref<ReferenceLayer[]>([])
const gridZoom = ref<number | null>(null)
const showMeshIds = ref(false)
const referenceStatus = reactive<Record<string, string>>({})
let referenceScene: ReferenceLayerScene | undefined
const pointclouds = ref<PointCloudItem[]>([])
const loading = ref(false)
const activePointcloud = shallowRef<PointCloudItem | null>(null)
const currentPointcloud = computed(() => activePointcloud.value?.name ?? '')
const pointSize = ref(2)
const cloudColor = ref<CloudColor>('height')
const intensityRange = ref<IntensityRange>([0, 1])
const cloudGamma = ref(1)
const cloudOpacity = ref(1)
const groundLabels = shallowRef<GroundLabels | null>(null)
const groundFilter = ref<GroundFilter>('all')
const cloudInspectorSettings = computed(() => ({
  color: cloudColor.value,
  range: intensityRange.value,
  pointSize: pointSize.value,
  opacity: cloudOpacity.value,
  gamma: cloudGamma.value,
  mapping: groundLabels.value,
  filter: groundFilter.value,
}))
const cloudMappings = new Map<string, GroundLabels>()
const emptyLabels = { ground: new Set<number>(), nonGround: new Set<number>() }
let originalClassifications: any = null
let previousRenderer: { edl: boolean; hq: boolean } | null = null
let cloudLoadVersion = 0
const mousePos = ref<MousePos | null>(null)
const initError = ref('')
const cloudLoadError = ref('')
const viewMode = ref<ViewMode>('2D')
const reversingLanelet = ref(false)
let applyViewMode: ReturnType<typeof createViewModeController> | undefined
const exportFormat = ref<ExportFormat | null>(null)
const exchangeMode = ref<MapExchangeMode | null>(null)
const helpOpen = ref(false)
const helpTitle = ref('')
const helpLines = ref<string[]>([])
const snapOpen = ref(false)
const cloudImportOpen = ref(false)
const originOpen = ref(false)
const validationOpen = ref(false)
const savingMap = ref(false)
const loadingMap = ref(false)

// 标注视图模式
const annotationOnlyMode = ref(false)
const vectorsVisible = ref(true)
const annotationOnTop = ref(true)      // 标注始终穿透点云显示(默认开启)

// 撤销/重做状态
const canUndo = ref(false)
const canRedo = ref(false)
const pendingLineSaves = ref(0)
interface LineSave {
  coords: number[]
  attrs: Record<string, string>
  laneletId?: number
  requestId: string
  selectAfterSave: boolean
  message: string
}
const lineSaveFailures = reactive(new Map<number, LineSave>())
const createdLineRoles = new Map<number, string>()

// 吸附设置与 DrawingManager 同步
const snapEnabled = ref(false)
const snapThreshold = ref(1.5)

// 校验结果(validateTopology / validateGeometry 直接返回 issue 数组)
const topoResult = ref<TopologyIssue[] | null>(null)
const geoResult = ref<GeometryIssue[] | null>(null)
const topoValidating = ref(false)
const geoValidating = ref(false)

// 是否通过(无问题)
const topoValid = computed(() => topoResult.value !== null && topoResult.value.length === 0)
const geoValid = computed(() => geoResult.value !== null && geoResult.value.length === 0)

let viewer: any = null
// 将 viewer 暴露为响应式 ref,供子组件(如 LaneletPanel)inject 使用
// Potree viewer 同样使用 shallowRef,避免深度代理内部 THREE 对象
const viewerRef = shallowRef<any>(null)
provide('viewer', viewerRef)

// DrawingManager 通过 provide 传给 LineStringPanel / LaneletPanel
// 使用 shallowRef + markRaw: 只跟踪 null/非 null 变化,不深度代理 THREE 对象
// (THREE.js 的事件系统和方法通过 Vue Proxy 访问时 this 绑定错乱,
//  导致 geometry.attributes.position 返回 undefined、dispose 崩溃等)
const drawingManagerRef = shallowRef<DrawingManager | null>(null)
provide('drawingManager', drawingManagerRef)
const sketch = useWorkspaceSketch(drawingManagerRef)
const { mode: sketchMode, points: sketchPoints, ring: polygonRing, error: sketchError,
  distances: measurementDistances, totalDistance: measurementTotal } = sketch
const polygonKind = ref<FeatureKind | ''>('')
const hasPolygonDraft = computed(() => sketchMode.value === 'polygon' && sketchPoints.value.length > 0)

// 前端内部线段 id -> 后端 LineString id 的映射
// 用 reactive(Map) 使子组件能响应式读取后端 ID 用于统一显示
const lineIdMap = reactive(new Map<number, number>())
provide('lineIdMap', lineIdMap)

// 传给 LaneletPanel 的 LineString 列表(使用后端 id,用于选择左右边界)
interface LineStringForLanelet {
  id: number
  type: string
  subtype: string
  pointCount: number
}
const linestringsForLanelet = ref<LineStringForLanelet[]>([])

const selectedAnnotations = shallowRef<AnnotationSelection[]>([])
const selectedAnnotation = computed(() => selectedAnnotations.value.length === 1 ? selectedAnnotations.value[0] : null)
const pointSelectionMode = ref(false)
const nativeGeometry = shallowRef<SelectionGeometry | null>(null)
const rememberedInternalIds = new Map<number, number>()
const selectionCommands = ref<string[]>([])
const selectionCommandError = ref('')
const selectionCommandBusy = ref(false)
const selectionCommandRevision = ref<number>()
const commandSelection = computed(() => selectedAnnotations.value.every(item =>
  ['point', 'line', 'polygon', 'area', 'lanelet'].includes(item.kind)) ? selectedAnnotations.value : [])
const annotationLabels: Record<AnnotationSelection['kind'], string> = {
  point: 'Vertex', polygon: 'Polygon', area: 'Area', line: 'LineString', lanelet: 'Lanelet', 'traffic-light': 'Traffic Light', regulatory: 'Regulatory Element',
  'directional-marking': 'Directional Marking', 'hd-feature': 'Map Feature',
}
watch(commandSelection, async (selection, _previous, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  selectionCommands.value = []
  selectionCommandError.value = ''
  selectionCommandRevision.value = undefined
  drawingManagerRef.value?.setCommandPointIds(selection.filter(item => item.kind === 'point').map(item => item.id))
  if (!selection.length) return
  try {
    const available = await getAvailableSelectionCommands(selection)
    if (stale) return
    selectionCommandRevision.value = available.revision
    selectionCommands.value = available.commands
  } catch (error) {
    if (!stale) selectionCommandError.value = error instanceof Error ? error.message : 'Failed to load actions'
  }
})
const selectedBoundaryPair = computed<[number, number] | null>(() => {
  const [left, right] = selectedAnnotations.value
  return selectedAnnotations.value.length === 2 && left?.kind === 'line' && right?.kind === 'line'
    ? [left.id, right.id] : null
})
const boundaryPairReason = computed(() => {
  for (const id of selectedBoundaryPair.value ?? []) {
    const line = linestringsForLanelet.value.find(item => item.id === id)
    if (!line) return `Boundary #${id} is not available yet`
    if (['stop_line', 'hd_feature_outline', 'directional_marking_outline'].includes(line.type)) {
      return `LineString #${id} cannot be used as a lane boundary`
    }
  }
  return ''
})
const selectedLanelets = computed(() => selectedAnnotations.value.every(item => item.kind === 'lanelet')
  ? selectedAnnotations.value.map(item => item.id) : [])
const selectedDetail = shallowRef<AnnotationDetail | null>(null)
const selectionError = ref('')
const hdFeatures = ref<FeatureRecord[]>([])
const featureLayer = ref<FeatureKind>('road_group')
const newFeatureKind = ref<FeatureKind | null>(null)
const newFeatureLanelets = ref<number[]>([])
const newFeatureBoundaries = ref<number[]>([])
const newFeatureRing = ref<MapPosition[]>()

type ContextFeature = FeatureKind | 'traffic-light' | 'regulatory' | 'directional-marking'

const contextRing = computed(() => {
  const target = selectedAnnotation.value
  if (target?.kind !== 'polygon' && target?.kind !== 'area' && target?.kind !== 'line') return undefined
  const paths = selectedDetail.value?.paths
  if (!paths || paths.length !== 1 || paths[0].coords.length < 9) return undefined
  if (target.kind === 'line' && selectedDetail.value?.relations[0]?.ids.length) return undefined
  const coords = paths[0].coords
  const points: MapPosition[] = []
  for (let i = 0; i < coords.length; i += 3) points.push([coords[i], coords[i + 1], coords[i + 2]])
  if (points.at(-1)?.every((value, index) => value === points[0][index])) points.pop()
  try {
    return closePolygon(points)
  } catch {
    return undefined
  }
})

const contextLanelets = computed(() => selectedLanelets.value.length ? selectedLanelets.value :
  selectedAnnotation.value?.kind === 'line' ? selectedDetail.value?.relations[0]?.ids ?? [] : [])

const contextFeatureActions = computed<{ kind: ContextFeature; label: string }[]>(() => {
  const actions: { kind: ContextFeature; label: string }[] = []
  if (contextRing.value) for (const kind of AREA_KINDS) actions.push({ kind, label: FEATURE_LABELS[kind] })
  const hasSelectedLine = selectedAnnotation.value?.kind === 'line'
  if (hasSelectedLine || contextLanelets.value.length) {
    actions.push({ kind: 'traffic-light', label: 'Traffic Light' }, { kind: 'traffic_sign', label: 'Traffic Sign' },
      { kind: 'directional-marking', label: 'Directional Marking' })
  }
  if (contextLanelets.value.length) {
    if (selectedLanelets.value.length <= 1) actions.push({ kind: 'road_group', label: 'Road Group' })
    actions.push({ kind: 'speed_limit', label: 'Speed Limit' }, { kind: 'regulatory', label: 'Regulatory Element' })
  }
  return actions
})
const selectedHdFeature = computed(() => selectedAnnotation.value?.kind === 'hd-feature'
  ? hdFeatures.value.find(item => item.id === selectedAnnotation.value?.id) : undefined)
const activeFeatureKind = computed(() => selectedHdFeature.value?.kind ?? newFeatureKind.value)
const visibleFeatures = computed(() => hdFeatures.value.filter(item => item.kind === featureLayer.value))
const roadGroupDetail = computed<AnnotationDetail | null>(() => {
  const feature = selectedHdFeature.value
  if (feature?.kind !== 'road_group') return null
  return {
    label: 'Road Group', attrs: {}, relations: [],
    paths: (feature.display_paths ?? []).map((path, index) => ({
      label: feature.lanelet_ids?.[index] !== undefined ? `Lanelet #${feature.lanelet_ids[index]} Centerline` : `Centerline ${index + 1}`,
      coords: path.flat(),
    })),
  }
})
const savingLineProperties = ref(false)
const linePropertiesError = ref('')
const speedStation = ref(0)
const speedDirection = ref<'forward' | 'backward'>('forward')
const speedResult = ref('')
const markings = ref<DirectionalMarking[]>([])
const markingDraft = ref<DirectionalMarkingInput | null>(null)
const markingStep = ref<'center' | 'heading' | 'ready' | null>(null)
const markingBusy = ref(false)
const generatingCenterlines = ref(false)
const centerlineReportOpen = ref(false)
const centerlineReport = shallowRef<CenterlineReport | null>(null)
const vertex = useVertexEditor(drawingManagerRef, onVertexCommitted)
const { editing: vertexEditing, changed: vertexChanged, saving: vertexSaving, draft: vertexDraft,
  error: vertexError, selected: selectedVertex, references: vertexReferences, position: vertexPosition } = vertex
const mapEditBusy = computed(() =>
  markingBusy.value || pendingLineSaves.value > 0 || reversingLanelet.value || savingLineProperties.value ||
  savingMap.value || loadingMap.value || selectionCommandBusy.value || vertexSaving.value || generatingCenterlines.value || !!smoothingPanel.value?.busy || !!laneletAction.value?.committing ||
  !!featureInspector.value?.busy)
watch(() => lineStringPanel.value?.isDrawingMode, drawing => {
  if (!drawing && (drawingTool.value === 'polyline' || drawingTool.value === 'curve')) drawingTool.value = 'select'
})
const confirmingDelete = ref(false)
const canDeleteSelection = computed(() => vectorsVisible.value && selectedAnnotations.value.length > 0
  && !confirmingDelete.value && !mapEditBusy.value && !vertexEditing.value && !sketchMode.value
  && !lineStringPanel.value?.isDrawingMode && !markingStep.value)
const undoDisabled = computed(() => mapEditBusy.value || vertexEditing.value ||
  (sketchMode.value ? !sketchPoints.value.length :
    lineStringPanel.value?.isDrawingMode ? !lineStringPanel.value.pointCount : !canUndo.value))

async function confirmProjectReturn(): Promise<boolean> {
  if (mapEditBusy.value || hasPendingProjectWrites()) {
    ElMessage.info('Please wait for the current operation to finish before leaving')
    return false
  }
  const hasDraft = vertexChanged.value || hasPolygonDraft.value || !!lineStringPanel.value?.pointCount || lineSaveFailures.size > 0 ||
    !!(markingStep.value && markingDraft.value) || !!featureInspector.value?.hasGeometryDraft ||
    !!trafficLightPanel.value?.hasGeometryDraft
  if (hasDraft) {
    try {
      await ElMessageBox.confirm('You have an unsaved drawing draft. Leaving will discard it.', 'Back to Projects', {
        confirmButtonText: 'Discard & Leave', cancelButtonText: 'Keep Drawing', type: 'warning',
      })
    } catch {
      return false
    }
  }
  return !mapEditBusy.value && !hasPendingProjectWrites()
}

defineExpose({ confirmProjectReturn })
const canSmooth = computed(() => selectedAnnotation.value?.kind === 'line' && !!selectedDetail.value &&
  (!!selectedDetail.value.relations[0]?.ids.length || !!selectedDetail.value.attrs.boundary_roles ||
    ['road_border', 'curbstone', 'line_thin', 'line_thick'].includes(selectedDetail.value.attrs.type)))
const canEditVertices = computed(() => selectedAnnotation.value?.kind === 'lanelet' || canSmooth.value)

async function beginVertexEditing() {
  if (!canEditVertices.value || !selectedDetail.value || !await confirmToolChange(true)) return
  setPointSelection(false)
  finishSketch()
  stopDrawingInteraction()
  drawingTool.value = 'select'
  const version = selectionVersion
  await refreshSelectedDetail()
  if (version === selectionVersion && selectedDetail.value) vertex.start(selectedDetail.value)
}

function onDetailPoint(position: MapPosition, lineId?: number, pointId?: number, multi = false) {
  if (vertexEditing.value && lineId !== undefined && pointId !== undefined) {
    vertex.choose({ position, lineId, pointId })
  } else if (pointId !== undefined && (pointSelectionMode.value || multi)) {
    const currentPoints = selectedAnnotations.value.filter(item => item.kind === 'point')
    const point = { kind: 'point', id: pointId } as const
    void applySelection(multi ? [...currentPoints.filter(item => item.id !== pointId), point] : [point])
  } else if (!vertexEditing.value) drawingManagerRef.value?.showSelectedPoint(position)
}

function updateVertexCoordinate(index: number, event: Event) {
  const value = (event.target as HTMLInputElement).valueAsNumber
  const coordinates = [...vertexDraft.value]
  coordinates[index] = Number.isFinite(value) ? value : null
  vertex.setDraft(coordinates)
}

async function reloadVertexEditor() {
  vertex.cancel()
  await beginVertexEditing()
}

async function confirmVertexDiscard() {
  if (!vertexEditing.value) return true
  if (vertexSaving.value) return false
  if (vertexChanged.value) {
    try {
      await ElMessageBox.confirm('You have unsaved vertex coordinate changes.', 'Discard Vertex Changes', {
        confirmButtonText: 'Discard', cancelButtonText: 'Keep Editing', type: 'warning',
      })
    } catch { return false }
  }
  vertex.cancel()
  return true
}

async function runCenterlineGeneration(id?: number) {
  if (mapEditBusy.value || vertexEditing.value || sketchMode.value || lineStringPanel.value?.isDrawingMode) return
  generatingCenterlines.value = true
  try {
    const report = await generateCenterlines(id)
    for (const lane of report.lanes) {
      drawingManagerRef.value?.setLaneletCenterline(lane.id, lane.centerline?.coords)
      laneletPanel.value?.updateGeometry(lane)
    }
    await refreshSelectedDetail()
    centerlineReport.value = report
    centerlineReportOpen.value = true
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : 'Failed to generate centerlines')
  } finally { generatingCenterlines.value = false }
}

const markingError = ref('')
const markingHistoryIds = new Map<number, { id: number }>()
const selectedLaneletId = computed(() => selectedAnnotation.value?.kind === 'lanelet'
  ? selectedAnnotation.value.id : null)
provide('annotationSelection', selectedAnnotation)

const baseElementLayers = [
  { id: 'road_boundaries', name: 'Road Boundaries' },
  { id: 'lane_boundaries', name: 'Lane Boundaries' },
  { id: 'lanelets', name: 'Lanelets' },
  { id: 'stop_lines', name: 'Stop Lines' },
  { id: 'native_polygons', name: 'Polygon' },
  { id: 'native_areas', name: 'Area' },
  { id: 'directional_markings', name: 'Directional Markings' },
  { id: 'traffic_lights', name: 'Traffic Lights' },
]

const workspaceLayers = computed<WorkspaceLayer[]>(() => {
  const elements = [...baseElementLayers, ...Object.entries(FEATURE_LABELS).map(([id, name]) => ({ id, name }))]
  const amount = (id: string) => {
    if (id === 'directional_markings') return markings.value.length
    if (id === 'lanelets') return laneCount.value
    if (id === 'traffic_lights') return lightCount.value
    if (id === 'native_polygons' || id === 'native_areas') return nativeGeometry.value?.shapes.filter(
      shape => shape.kind === (id === 'native_polygons' ? 'polygon' : 'area')).length ?? 0
    if (baseElementLayers.some(item => item.id === id)) return [...lineLayerIds.values()].filter(ids => ids.includes(id)).length
    return hdFeatures.value.filter(item => item.kind === id).length
  }
  return [
    ...elements.map(item => ({
      ...item, group: 'elements' as const, visible: layerVisibility[item.id] ?? true,
      state: amount(item.id) > 0 ? 'ready' as const : 'empty' as const,
      active: activeLayer.value === item.id, editable: !['native_polygons', 'native_areas'].includes(item.id),
    })),
    { id: 'pointcloud', name: 'Point Cloud', group: 'base', visible: !annotationOnlyMode.value,
      state: activePointcloud.value ? 'ready' : 'empty' },
    ...referenceLayers.value.map(layer => ({
      id: layer.id, name: layer.name, group: layer.kind === 'reflectivity' ? 'base' as const : 'reference' as const,
      visible: layerVisibility[layer.id] ?? false, state: layer.state,
      detail: [layer.reason, referenceStatus[layer.id], layer.attribution].filter(Boolean).join(' · '),
    })),
  ]
})

const workspaceMenus = computed(() => [
  { name: 'File', items: [
    { id: 'load', label: 'Open Working Map', disabled: mapEditBusy.value },
    { id: 'save', label: 'Save Working Map', disabled: mapEditBusy.value },
    { id: 'pcd', label: 'Import PCD', divided: true },
    { id: 'import-lanelet2', label: 'Import Lanelet2 Map', disabled: mapEditBusy.value },
    { id: 'import-opendrive', label: 'Import OpenDRIVE Map', disabled: mapEditBusy.value },
    { id: 'import-trajectory', label: 'Import Trajectory' },
    { id: 'import-meta', label: 'Import PCD Map Metadata' },
    { id: 'export-lanelet2', label: 'Export Lanelet2', divided: true },
    { id: 'export-opendrive', label: 'Export OpenDRIVE' },
    { id: 'export-config', label: 'Export Map Config' },
  ] },
  { name: 'Edit', items: [
    { id: 'undo', label: 'Undo', disabled: undoDisabled.value },
    { id: 'redo', label: 'Redo', disabled: !canRedo.value || mapEditBusy.value || vertexEditing.value },
    { id: 'clear', label: 'Clear Selection', disabled: !selectedAnnotations.value.length || !!laneletAction.value?.committing },
    { id: 'remove', label: 'Delete Selection', divided: true, disabled: !canDeleteSelection.value },
  ] },
  { name: 'Check', items: [
    { id: 'topology', label: 'Topology Check', disabled: topoValidating.value },
    { id: 'geometry', label: 'Geometry Check', disabled: geoValidating.value },
    { id: 'preflight', label: 'Export Preflight' },
  ] },
  { name: 'Help', items: [
    { id: 'help', label: 'User Guide' }, { id: 'keys', label: 'Keyboard Shortcuts' }, { id: 'formats', label: 'Supported Formats' },
  ] },
  { name: 'Setting', items: [
    { id: 'origin', label: 'Project Coordinates' }, { id: 'layers', label: 'Layers' }, { id: 'snap', label: 'Snap Settings' },
  ] },
])

const workspaceHelp: Record<string, { title: string; lines: string[] }> = {
  help: { title: 'User Guide', lines: [
    'Bind a point cloud at the project entry, or use File → Import PCD to add a new point cloud.',
    'Pick a drawing tool from the left bar to add points on the canvas. Select any feature to inspect and edit its details on the right.',
    'Use Check to validate topology and geometry, or File to export Lanelet2 / OpenDRIVE maps.',
  ] },
  keys: { title: 'Keyboard Shortcuts', lines: [
    'Ctrl / ⌘ + S: Save Working Map', 'Ctrl / ⌘ + Z: Undo (or undo last anchor while drawing)',
    'Ctrl / ⌘ + Y or Shift + Ctrl / ⌘ + Z: Redo', 'Enter or Double-Click: Finish line · Esc: Cancel drawing or clear selection', 'Delete: Delete selected feature(s)', 'Right-drag: Pan canvas',
  ] },
  formats: { title: 'Supported Formats', lines: [
    `Vector Map Builder ${version}`,
    'Point Cloud Import · PCD, PLY, LAS, LAZ', 'Working Map · Project JSON', 'Map Export · Lanelet2 OSM, OpenDRIVE 1.7',
  ] },
}

function runWorkspaceCommand(command: string) {
  const help = workspaceHelp[command]
  if (help) {
    helpTitle.value = help.title
    helpLines.value = help.lines
    helpOpen.value = true
    return
  }
  switch (command) {
    case 'load': void handleLoadMap(); break
    case 'save': void handleSaveMap(); break
    case 'pcd': cloudImportOpen.value = true; break
    case 'export-lanelet2': case 'preflight': exportFormat.value = 'lanelet2'; break
    case 'export-opendrive': exportFormat.value = 'opendrive'; break
    case 'import-lanelet2': exchangeMode.value = 'lanelet2'; break
    case 'import-opendrive': exchangeMode.value = 'opendrive'; break
    case 'import-trajectory': exchangeMode.value = 'trajectory'; break
    case 'import-meta': exchangeMode.value = 'pcd-meta'; break
    case 'export-config': void handleExportConfig(); break
    case 'undo': handleUndo(); break
    case 'redo': handleRedo(); break
    case 'clear': void selectAnnotation(null); break
    case 'remove': void removeSelection(); break
    case 'topology': void runTopologyValidation(); break
    case 'geometry': void runGeometryValidation(); break
    case 'origin': originOpen.value = true; break
    case 'layers': void openInspectorPage('layers'); break
    case 'snap': snapOpen.value = true; break
  }
}

async function removeSelection() {
  if (!canDeleteSelection.value) return
  confirmingDelete.value = true
  const selection = [...selectedAnnotations.value]
  const version = selectionVersion
  try {
    const revision = await getGeometryRevision()
    await ElMessageBox.confirm(`Delete ${selection.length} selected feature(s)?`, 'Confirm Delete', {
      confirmButtonText: 'Delete', cancelButtonText: 'Cancel', type: 'warning',
    })
    if (version === selectionVersion) {
      await runSelectionCommand({ command: 'delete_selection', options: {} }, { selection, revision })
    }
  } catch (error) {
    if (error instanceof Error) ElMessage.error(error.message)
  } finally {
    confirmingDelete.value = false
  }
}

async function openInspectorPage(page: InspectorPage) {
  inspectorPage.value = page
  if (page === 'layers') {
    await nextTick()
    if (inspectorPage.value === page) layerCatalog.value?.show()
  }
}


function stopDrawingInteraction() {
  drawingManagerRef.value?.stopDrawing()
  if (activeEditor.value === 'traffic-light') trafficLightPanel.value?.cancelPick()
  if (activeEditor.value === 'hd-feature') featureInspector.value?.cancelPick()
  if (markingStep.value) cancelMarking()
}

function showEditor(editor: AnnotationSelection['kind']) {
  if (activeEditor.value !== editor) stopDrawingInteraction()
  activeEditor.value = editor
  inspectorPage.value = 'elements'
  inspectorBody.value?.scrollTo({ top: 0 })
}

let confirmingSketch = false

async function confirmToolChange(includeLineDraft = false) {
  if (mapEditBusy.value || confirmingSketch || !await confirmVertexDiscard()) return false
  const draft = hasPolygonDraft.value ? 'polygon' :
    includeLineDraft && lineStringPanel.value?.pointCount ? 'line' : ''
  if (!draft) return true
  confirmingSketch = true
  try {
    await ElMessageBox.confirm(`Switching tools will discard your unsaved ${draft} draft.`, 'Switch Tool', {
      confirmButtonText: 'Discard & Switch', cancelButtonText: 'Keep Drawing', type: 'warning',
    })
    return !mapEditBusy.value
  } catch {
    return false
  } finally {
    confirmingSketch = false
  }
}

function finishSketch() {
  if (!sketchMode.value) return
  sketch.exit()
  polygonKind.value = ''
  drawingTool.value = 'select'
  toolSelectionVersion++
}

function setPointSelection(enabled: boolean) {
  pointSelectionMode.value = enabled
  drawingManagerRef.value?.setCommandPointMode(enabled)
}

async function togglePointSelection() {
  if (pointSelectionMode.value) {
    setPointSelection(false)
    return
  }
  if (!drawingManagerRef.value || !await confirmToolChange(true)) return
  finishSketch()
  stopDrawingInteraction()
  drawingTool.value = 'select'
  try {
    await refreshNativeSelectionGeometry()
    setPointSelection(true)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : 'Failed to load vertex')
  }
}

async function refreshNativeSelectionGeometry() {
  const geometry = await getSelectionGeometry()
  nativeGeometry.value = geometry
  drawingManagerRef.value?.updateSelectionGeometry(geometry)
}

function nativeSelectionDetail(target: AnnotationSelection): AnnotationDetail | null {
  if (target.kind === 'point') {
    const point = nativeGeometry.value?.points.find(item => item.id === target.id)
    return point ? { label: 'Vertex', attrs: {}, relations: [], paths: [{ label: 'Coordinates', coords: point.coords }] } : null
  }
  const shape = nativeGeometry.value?.shapes.find(item => item.kind === target.kind && item.id === target.id)
  return shape ? { label: annotationLabels[shape.kind], attrs: shape.attrs, relations: [],
    paths: shape.paths.map((coords, index) => ({ label: index ? `Inner Ring ${index}` : 'Outer Ring', coords })) } : null
}

async function runSelectionCommand(
  request: SelectionCommandRequest | { command: 'delete_selection'; options: Record<string, never> },
  context?: { selection: AnnotationSelection[]; revision: number },
) {
  const editor = drawingManagerRef.value
  const revision = context?.revision ?? selectionCommandRevision.value
  if (!editor || mapEditBusy.value || revision === undefined || vertexEditing.value) return
  const selection = context?.selection ?? [...commandSelection.value]
  const deleting = request.command === 'delete_selection'
  const reloadRules = deleting && selection.some(item => item.kind === 'traffic-light' || item.kind === 'regulatory')
  selectionCommandBusy.value = true
  selectionCommandError.value = ''
  try {
    const result = await executeSelectionCommand(selection, request.command, request.options, revision)
    if (result.history) {
      const token = result.history
      const restore = async (direction: 'undo' | 'redo') => {
        const revision = await getGeometryRevision()
        const restored = await restoreSelectionCommand(token, direction, revision)
        await syncSelectionEdit(restored.target ? [restored.target] : deleting && direction === 'redo' ? [] : selection, reloadRules)
      }
      editor.pushHistory({
        type: 'selection_command', description: result.message,
        undo: () => restore('undo'), redo: () => restore('redo'),
      })
      await syncSelectionEdit(result.target ? [result.target] : deleting ? [] : selection, reloadRules)
    }
    if (result.report) {
      centerlineReport.value = result.report
      centerlineReportOpen.value = true
    } else {
      ElMessage.success(result.message)
    }
  } catch (error) {
    selectionCommandError.value = error instanceof Error ? error.message : 'Command failed'
    if (deleting) ElMessage.error(selectionCommandError.value)
  } finally {
    selectionCommandBusy.value = false
  }
}

async function syncSelectionEdit(selection: AnnotationSelection[], reloadRules = false) {
  await refreshAllFromBackend(true)
  if (reloadRules) await Promise.all([trafficLightPanel.value?.reload(), regulatoryPanel.value?.reload()])
  const editor = drawingManagerRef.value
  await applySelection(selection.filter(item => {
    if (item.kind === 'point') return nativeGeometry.value?.points.some(point => point.id === item.id)
    if (item.kind === 'line') return linestringsForLanelet.value.some(line => line.id === item.id)
    if (item.kind === 'lanelet') return editor?.hasLaneletMesh(item.id)
    if (item.kind === 'hd-feature') return hdFeatures.value.some(feature => feature.id === item.id)
    if (item.kind === 'directional-marking') return markings.value.some(marking => marking.id === item.id)
    if (item.kind === 'polygon' || item.kind === 'area') {
      return nativeGeometry.value?.shapes.some(shape => shape.kind === item.kind && shape.id === item.id)
    }
    return true
  }))
}

async function toggleMeasurement() {
  setPointSelection(false)
  if (sketchMode.value === 'measure') {
    finishSketch()
    return
  }
  if (!drawingManagerRef.value || !await confirmToolChange(true)) return
  finishSketch()
  stopDrawingInteraction()
  void selectAnnotation(null)
  drawingTool.value = 'select'
  toolSelectionVersion++
  sketch.start('measure')
}

async function activateDrawingTool(tool: DrawingTool) {
  if (!await confirmToolChange(true)) return false
  setPointSelection(false)
  finishSketch()
  toolSelectionVersion++
  drawingTool.value = tool
  if (tool !== 'select' && !vectorsVisible.value) toggleVectors()
  stopDrawingInteraction()
  inspectorPage.value = 'elements'
  inspectorBody.value?.scrollTo({ top: 0 })
  if (tool === 'select') {
    newFeatureKind.value = null
    return true
  }
  void selectAnnotation(null)
  if (tool === 'polygon') {
    sketch.start('polygon')
    return true
  }
  if (tool === 'polyline' || tool === 'curve') {
    showEditor('line')
    activeLayer.value = ''
    lineStringPanel.value?.startDrawingTool(tool)
    return true
  }
  return true
}

let selectionVersion = 0
let toolSelectionVersion = 0
let highlightedLinks: number[] = []

function setHighlight(target: AnnotationSelection, enabled: boolean) {
  const manager = drawingManagerRef.value
  switch (target.kind) {
    case 'line': manager?.highlightLine(target.id, enabled); break
    case 'lanelet': manager?.highlightLanelet(target.id, enabled); break
    case 'traffic-light': manager?.highlightTrafficLight(target.id, enabled); break
    case 'directional-marking': manager?.highlightDirectionalMarking(target.id, enabled); break
    case 'hd-feature': manager?.highlightHdFeature(target.id, enabled); break
    case 'polygon':
    case 'area': manager?.highlightCommandShape(target.id, enabled); break
  }
}

function sameAnnotation(a: AnnotationSelection, b: AnnotationSelection) {
  return a.kind === b.kind && a.id === b.id
}

function selectAnnotation(target: AnnotationSelection | null) {
  return applySelection(target ? [target] : [])
}

function selectOnCanvas(target: AnnotationSelection | null, extend: boolean) {
  if (!vectorsVisible.value || sketchMode.value || selectionCommandBusy.value || laneletAction.value?.committing || featureInspector.value?.busy) return
  drawingManagerRef.value?.focusCanvas()
  if (extend && !target) return
  if (!extend || !target) {
    void selectAnnotation(target)
    return
  }
  const current = selectedAnnotations.value
  void applySelection(current.some(item => sameAnnotation(item, target))
    ? current.filter(item => !sameAnnotation(item, target)) : [...current, target])
}

async function applySelection(targets: AnnotationSelection[]) {
  if (vertexEditing.value && !await confirmVertexDiscard()) return
  const version = ++selectionVersion
  drawingManagerRef.value?.showSelectedPoint()
  cancelMarking()
  newFeatureKind.value = null
  newFeatureLanelets.value = []
  newFeatureBoundaries.value = []
  newFeatureRing.value = undefined
  speedResult.value = ''
  for (const item of selectedAnnotations.value) setHighlight(item, false)
  for (const id of highlightedLinks) drawingManagerRef.value?.highlightLanelet(id, false)
  highlightedLinks = []
  selectedAnnotations.value = targets
  selectedDetail.value = null
  selectionError.value = ''
  linePropertiesError.value = ''
  if (targets.length > 1) {
    inspectorPage.value = 'elements'
    inspectorBody.value?.scrollTo({ top: 0 })
    for (const item of targets) setHighlight(item, true)
    return
  }
  const target = selectedAnnotation.value
  if (!target) return
  showEditor(target.kind)
  if (target.kind === 'hd-feature' && selectedHdFeature.value) featureLayer.value = selectedHdFeature.value.kind
  setHighlight(target, true)
  if (target.kind === 'hd-feature') return
  if (target.kind === 'point' || target.kind === 'polygon' || target.kind === 'area') {
    selectedDetail.value = nativeSelectionDetail(target)
    return
  }
  if (target.kind === 'directional-marking') {
    const marking = markings.value.find(item => item.id === target.id)
    if (marking) markingDraft.value = { ...marking, center: [...marking.center] }
  }
  try {
    const detail = await annotationDetail(target)
    if (version !== selectionVersion) return
    selectedDetail.value = detail
    if (target.kind === 'regulatory') {
      highlightedLinks = detail.relations[0]?.ids ?? []
      for (const id of highlightedLinks) drawingManagerRef.value?.highlightLanelet(id, true)
    }
  } catch (error: any) {
    if (version === selectionVersion) selectionError.value = error?.message || 'Failed to load feature details'
  }
}

function clearIfSelected(target: AnnotationSelection): void {
  const selected = selectedAnnotations.value
  const remaining = selected.filter(item => !sameAnnotation(item, target))
  if (remaining.length !== selected.length) {
    void applySelection(remaining)
  }
}

function switchViewMode(mode: ViewMode) {
  if (!applyViewMode) return
  applyViewMode(mode)
  viewMode.value = mode
}

function zoomToBounds(bounds: any) {
  const THREE = getTHREE()
  if (!viewer || !THREE || bounds.isEmpty()) return
  const node = new THREE.Object3D()
  node.boundingBox = bounds.expandByScalar(0.1)
  viewer.controls.stop()
  viewer.zoomTo(node, 1.15, 0)
}

function fitWorkspace() {
  const THREE = getTHREE()
  if (!viewer || !THREE) return
  const clouds = viewer.scene.pointclouds.filter((cloud: { visible: boolean }) => cloud.visible)
  const bounds = clouds.length ? viewer.getBoundingBox(clouds) : new THREE.Box3()
  drawingManagerRef.value?.expandAnnotationBounds(bounds)
  zoomToBounds(bounds)
}

function focusSelectedFeatures() {
  const THREE = getTHREE()
  if (!THREE || !vectorsVisible.value) return
  const bounds = new THREE.Box3()
  const selection = selectedAnnotation.value?.kind === 'regulatory'
    ? highlightedLinks.map(id => ({ kind: 'lanelet' as const, id }))
    : selectedAnnotations.value
  drawingManagerRef.value?.expandSelectionBounds(bounds, selection)
  zoomToBounds(bounds)
}

function toggleVectors() {
  vectorsVisible.value = !vectorsVisible.value
  drawingManagerRef.value?.setVectorVisibility(vectorsVisible.value)
}

const showDirections = ref(true)
function toggleDirections() {
  showDirections.value = !showDirections.value
  drawingManagerRef.value?.setLaneDirectionsVisible(showDirections.value)
}

const connectivityActive = ref(false)
const connectivityChecking = ref(false)
const connectivitySummary = ref<{ connected: number; disconnected: number } | null>(null)

function parseIdAttr(raw?: string): number[] {
  if (!raw) return []
  return raw.split(',').map(part => Number(part.trim())).filter(num => Number.isInteger(num) && num > 0)
}

async function refreshConnectivityOverlay(): Promise<void> {
  if (!drawingManagerRef.value) return
  connectivityChecking.value = true
  try {
    const lanelets = await listLaneletsWithGeometry()
    const validIds = new Set(lanelets.map(item => item.id))
    const neighbors = new Map<number, Set<number>>()
    const hasDangling = new Set<number>()
    for (const ll of lanelets) neighbors.set(ll.id, new Set())

    for (const ll of lanelets) {
      const refs = [...parseIdAttr(ll.attrs?.predecessor), ...parseIdAttr(ll.attrs?.successor)]
      for (const refId of refs) {
        if (!validIds.has(refId)) {
          hasDangling.add(ll.id)
        } else if (refId !== ll.id) {
          neighbors.get(ll.id)!.add(refId)
          neighbors.get(refId)!.add(ll.id)
        }
      }
    }

    const laneletStatus = new Map<number, boolean>()
    const lineStatus = new Map<number, boolean>()
    let connected = 0
    let disconnected = 0

    for (const ll of lanelets) {
      const isConnected = !hasDangling.has(ll.id) && (neighbors.get(ll.id)?.size ?? 0) > 0
      laneletStatus.set(ll.id, isConnected)
      if (isConnected) connected++
      else disconnected++

      for (const boundId of [ll.left_id, ll.right_id]) {
        if (typeof boundId === 'number') {
          const prev = lineStatus.get(boundId)
          lineStatus.set(boundId, prev === undefined ? isConnected : (prev && isConnected))
        }
      }
    }

    drawingManagerRef.value.setConnectivityOverlay(laneletStatus, lineStatus)
    connectivitySummary.value = { connected, disconnected }
    connectivityActive.value = true
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : 'Failed to check road connectivity')
  } finally {
    connectivityChecking.value = false
  }
}

function clearConnectivity(): void {
  connectivityActive.value = false
  connectivitySummary.value = null
  drawingManagerRef.value?.setConnectivityOverlay(null)
}

async function toggleConnectivity(): Promise<void> {
  if (connectivityActive.value) {
    clearConnectivity()
    return
  }
  await refreshConnectivityOverlay()
}
 
function updateReferences() {
  referenceScene?.update()
}

watch([gridZoom, showMeshIds], ([zoom, ids]) => referenceScene?.configureGrid(zoom, ids))

async function loadReferenceLayers() {
  for (const old of referenceLayers.value) referenceScene?.setVisible(old, false)
  try {
    referenceLayers.value = await listReferenceLayers()
    for (const source of referenceLayers.value) {
      if (layerVisibility[source.id]) referenceScene?.setVisible(source, true)
    }
  } catch {
    referenceLayers.value = [
      {id:'reflectivity', kind:'reflectivity', name:'Reflectivity'},
      {id:'roads',kind:'map',name:'Street Map'}, {id:'satellite',kind:'satellite',name:'Satellite Imagery'},
      {id:'pos',kind:'pos',name:'POS Trajectory'}, {id:'grid',kind:'grid',name:'Tile Grid'}, {id:'tags',kind:'tags',name:'Labels'},
    ].map(layer => ({...layer, kind: layer.kind as ReferenceLayer['kind'], state:'unavailable', reason:'Reference layer service unavailable'}))
  }
}

function toggleLayer(id: string, visible: boolean) {
  layerVisibility[id] = visible
  if (id === 'pointcloud') {
    if (annotationOnlyMode.value === visible) toggleAnnotationOnly()
    return
  }
  const source = referenceLayers.value.find(layer => layer.id === id)
  if (source) {
    referenceScene?.setVisible(source, visible)
    return
  }
  if (Object.prototype.hasOwnProperty.call(FEATURE_LABELS, id)) drawingManagerRef.value?.setHdFeatureVisibility(id as FeatureKind, visible)
  else drawingManagerRef.value?.setLayerVisibility(id, visible)
  if (visible) return
  const selection = selectedAnnotation.value
  const selectedLayer = selection?.kind === 'hd-feature' ? selectedHdFeature.value?.kind
    : selection?.kind === 'directional-marking' ? 'directional_markings'
      : selection?.kind === 'lanelet' ? 'lanelets' : selection?.kind === 'traffic-light' ? 'traffic_lights'
        : selection?.kind === 'polygon' ? 'native_polygons' : selection?.kind === 'area' ? 'native_areas' : undefined
  const lineHidden = selection?.kind === 'line' && lineLayerIds.get(selection.id)?.every(layer => layerVisibility[layer] === false)
  if (selectedLayer === id || lineHidden) void selectAnnotation(null)
}

function activateLayer(id: string) {
  activeLayer.value = id
  if (Object.prototype.hasOwnProperty.call(FEATURE_LABELS, id)) {
    featureLayer.value = id as FeatureKind
    showEditor('hd-feature')
  } else if (id === 'traffic_lights') showEditor('traffic-light')
  else if (id === 'lanelets') showEditor('lanelet')
  else if (id === 'directional_markings') showEditor('directional-marking')
  else if (['road_boundaries', 'lane_boundaries', 'stop_lines'].includes(id)) lineStringPanel.value?.showList()
}

async function openStopLine(id: number) {
  if (!await confirmToolChange(true)) return
  finishSketch()
  stopDrawingInteraction()
  lineStringPanel.value?.showStopLine(id)
}

function rememberLineLayer(id: number, type: string, roles?: string) {
  const result = type === 'stop_line' ? ['stop_lines'] : roles === undefined
    ? [type === 'road_border' ? 'road_boundaries' : 'lane_boundaries']
    : roles.split(',').flatMap(role => role === 'road' ? ['road_boundaries'] : role === 'lane' ? ['lane_boundaries'] : [])
  lineLayerIds.set(id, result)
  drawingManagerRef.value?.setLineLayers(id, result)
}

async function refreshSelectedDetail() {
  const target = selectedAnnotation.value
  const version = selectionVersion
  if (!target || target.kind === 'hd-feature') return
  if (target.kind === 'point' || target.kind === 'polygon' || target.kind === 'area') {
    selectedDetail.value = nativeSelectionDetail(target)
    return
  }
  try {
    const detail = await annotationDetail(target)
    if (version === selectionVersion) {
      selectedDetail.value = detail
      selectionError.value = ''
    }
  } catch (error) {
    if (version === selectionVersion) selectionError.value = error instanceof Error ? error.message : 'Failed to load feature'
  }
}

function redrawLanelet(lane: LaneletGeometry) {
  const manager = drawingManagerRef.value
  if (!manager) return
  const direction = lane.attrs.direction === 'backward' ? 'backward' : 'forward'
  const color = LANELET_SUBTYPE_COLORS[lane.attrs.subtype ?? 'road'] ?? LANELET_SUBTYPE_COLORS.road
  manager.addLaneletMesh(lane.id, lane.left_coords, lane.right_coords, color, direction)
  manager.setLaneletCenterline(lane.id, lane.centerline?.coords)
  laneletPanel.value?.updateGeometry(lane)
}

async function refreshGeometry(lines: { id: number; coords: number[] }[], lanes: LaneletGeometry[]) {
  const manager = drawingManagerRef.value
  if (!manager) return
  for (const line of lines) manager.updateBoundaryGeometry(line.id, line.coords)
  for (const lane of lanes) redrawLanelet(lane)
  manager.refreshLayerVisibility()
  for (const item of selectedAnnotations.value) setHighlight(item, true)
  await refreshSelectedDetail()
  if (lanes.length && hdFeatures.value.some(feature => feature.kind === 'road_group')) {
    try {
      hdFeatures.value = await listHdFeatures()
      for (const feature of hdFeatures.value) if (feature.kind === 'road_group') manager.setHdFeature(feature)
    } catch (error) { ElMessage.warning(error instanceof Error ? error.message : 'Failed to refresh road group') }
  }
}

function onVertexCommitted(result: VertexMove) {
  return refreshGeometry(result.lines, result.lanes)
}

function onBoundaryGeometryEdited(result: BoundaryGeometryEdit) {
  return refreshGeometry([result], result.lanes)
}

function beginFeature(kind: FeatureKind) {
  void selectAnnotation(null)
  newFeatureKind.value = kind
}

async function openContextFeature(kind: ContextFeature) {
  if (!contextFeatureActions.value.some(item => item.kind === kind) || !await confirmToolChange(true)) return
  const lanelets = [...contextLanelets.value]
  const boundaries = selectedAnnotation.value?.kind === 'line' ? [selectedAnnotation.value.id] : []
  const ring = contextRing.value
  await selectAnnotation(null)
  setPointSelection(false)
  if (!vectorsVisible.value) toggleVectors()
  if (kind === 'traffic-light') {
    showEditor('traffic-light')
    trafficLightPanel.value?.createForLanelet(lanelets[0] ?? null)
  } else if (kind === 'regulatory') {
    showEditor('regulatory')
    regulatoryPanel.value?.createForLanelets(lanelets)
  } else if (kind === 'directional-marking') {
    showEditor('directional-marking')
    beginMarking()
  } else {
    showEditor('hd-feature')
    featureLayer.value = kind
    newFeatureLanelets.value = lanelets
    newFeatureBoundaries.value = boundaries
    newFeatureRing.value = AREA_KINDS.has(kind) ? ring : undefined
    newFeatureKind.value = kind
  }
}

function beginRoadGroupFromSelection() {
  const ids = selectedLanelets.value
  if (ids.length < 2 || mapEditBusy.value) return
  showEditor('hd-feature')
  featureLayer.value = 'road_group'
  newFeatureLanelets.value = [...ids]
  newFeatureKind.value = 'road_group'
}

function onFeatureSaved(feature: FeatureRecord) {
  if (sketchMode.value === 'polygon') finishSketch()
  hdFeatures.value = [...hdFeatures.value.filter(item => item.id !== feature.id), feature].sort((a,b) => a.id - b.id)
  drawingManagerRef.value?.setHdFeature(feature)
  featureLayer.value = feature.kind
  void selectAnnotation({kind:'hd-feature', id:feature.id})
}

function onFeatureRemoved(id: number) {
  hdFeatures.value = hdFeatures.value.filter(item => item.id !== id)
  drawingManagerRef.value?.removeHdFeature(id)
  clearIfSelected({kind:'hd-feature', id})
}

async function saveSelectedLineProperties(properties: LineProperties) {
  const current = selectedAnnotation.value
  if (current?.kind !== 'line' || savingLineProperties.value) return
  savingLineProperties.value = true
  linePropertiesError.value = ''
  try {
    const updated = await updateLineProperties(current.id, properties)
    const { type, subtype, boundary_roles: roles } = updated.attrs
    const internal = [...lineIdMap].find(([, id]) => id === current.id)?.[0]
    if (internal !== undefined) {
      drawingManagerRef.value?.updateLineType(internal, type, subtype)
      lineStringPanel.value?.updateEntry(internal, type, subtype)
      updateLineList(current.id, type, subtype)
      if (createdLineRoles.has(internal)) createdLineRoles.set(internal, roles ?? '')
    }
    rememberLineLayer(current.id, type, roles)
    drawingManagerRef.value?.refreshLayerVisibility()
    if (selectedAnnotation.value === current) await selectAnnotation(current)
  } catch (error) {
    if (selectedAnnotation.value === current) {
      linePropertiesError.value = error instanceof Error ? error.message : 'Failed to update line properties'
    }
  } finally {
    savingLineProperties.value = false
  }
}

async function querySpeed() {
  const lane = selectedLaneletId.value
  if (lane === null) return
  try {
    const result = await getEffectiveSpeed(lane, speedStation.value, speedDirection.value)
    if (selectedLaneletId.value !== lane) return
    speedResult.value = result ? `${result.value} ${result.unit} · Rule #${result.id}` : 'No speed limit rule at this location/direction'
  } catch (error) {
    speedResult.value = error instanceof Error ? error.message : 'Failed to query speed limit'
  }
}

async function reverseLanelet() {
  const id = selectedLaneletId.value
  const manager = drawingManagerRef.value
  if (id === null || !manager || reversingLanelet.value) return
  reversingLanelet.value = true
  try {
    const lane = await getLanelet(id)
    type Direction = 'forward' | 'backward'
    const old: Direction = lane.attrs.direction === 'backward' ? 'backward' : 'forward'
    const next: Direction = old === 'forward' ? 'backward' : 'forward'
    const apply = async (direction: Direction) => {
      const current = await getLanelet(id)
      await updateLanelet(id, { attrs: { ...current.attrs, direction } })
      manager.setLaneletDirection(id, direction)
      const updated = await getLanelet(id)
      manager.setLaneletCenterline(id, updated.centerline?.coords)
      laneletPanel.value?.updateGeometry(updated)
      if (selectedLaneletId.value === id) await selectAnnotation({ kind: 'lanelet', id })
    }
    await apply(next)
    manager.pushHistory({
      type: 'set_direction', description: '反转车道方向', undo: () => apply(old), redo: () => apply(next),
    })
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '车道方向更新失败')
  } finally {
    reversingLanelet.value = false
  }
}

function cancelMarking() {
  const manager = drawingManagerRef.value
  if (markingStep.value === 'center' || markingStep.value === 'heading') {
    manager?.stopPicking()
    if (manager) manager.onPointPicked = undefined
  }
  manager?.showMarkingPreview(null)
  markingStep.value = null
  markingDraft.value = null
  markingError.value = ''
}

function beginMarking() {
  const manager = drawingManagerRef.value
  if (!manager || markingBusy.value) return
  if (!activePointcloud.value || annotationOnlyMode.value) {
    ElMessage.warning('请先显示可拾取的点云')
    return
  }
  void selectAnnotation(null)
  markingStep.value = 'center'
  manager.onPointPicked = ({ x, y, z }) => {
    markingStep.value = 'heading'
    markingDraft.value = { center: [x, y, z], direction: 'straight', heading_deg: 0, length: 3, width: 1 }
    manager.onPointPicked = (second) => {
      const dx = second.x - x
      const dy = second.y - y
      if (Math.hypot(dx, dy) < 0.01) {
        ElMessage.warning('朝向点须与中心相隔至少 1 cm')
        manager.startPicking()
        return
      }
      manager.onPointPicked = undefined
      markingStep.value = 'ready'
      previewMarking({ heading_deg: (Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360 })
    }
    manager.startPicking()
  }
  manager.startPicking()
}

function previewMarking(patch: Partial<DirectionalMarkingInput>) {
  if (!markingDraft.value) return
  markingDraft.value = { ...markingDraft.value, ...patch }
  markingError.value = ''
  if (markingStep.value !== 'heading') drawingManagerRef.value?.showMarkingPreview(markingDraft.value)
}

function rememberMarking(marking: DirectionalMarking) {
  markings.value = [...markings.value.filter(item => item.id !== marking.id), marking].sort((a, b) => a.id - b.id)
  drawingManagerRef.value?.setDirectionalMarking(marking)
}

function forgetMarking(id: number) {
  markings.value = markings.value.filter(item => item.id !== id)
  drawingManagerRef.value?.removeDirectionalMarking(id)
  clearIfSelected({ kind: 'directional-marking', id })
}

function historyId(id: number) {
  const existing = markingHistoryIds.get(id)
  if (existing) return existing
  const handle = { id }
  markingHistoryIds.set(id, handle)
  return handle
}

async function restoreMarking(handle: { id: number }, marking: DirectionalMarking) {
  const restored = await createDirectionalMarking(marking)
  markingHistoryIds.delete(handle.id)
  handle.id = restored.id
  markingHistoryIds.set(handle.id, handle)
  rememberMarking(restored)
  await selectAnnotation({ kind: 'directional-marking', id: restored.id })
}

async function eraseMarking(id: number) {
  await deleteDirectionalMarking(id)
  forgetMarking(id)
}

async function replaceMarking(id: number, value: DirectionalMarkingInput) {
  const updated = await updateDirectionalMarking(id, value)
  rememberMarking(updated)
  await selectAnnotation({ kind: 'directional-marking', id })
  return updated
}

async function saveMarking() {
  const draft = markingDraft.value
  const manager = drawingManagerRef.value
  if (!draft || !manager || markingBusy.value || markingStep.value === 'heading') return
  if (!markingCorners(draft)) {
    markingError.value = '请输入有效朝向和大于零的长度、宽度。'
    return
  }
  markingBusy.value = true
  try {
    if (selectedAnnotation.value?.kind === 'directional-marking') {
      const old = markings.value.find(item => item.id === selectedAnnotation.value?.id)
      if (!old) return
      const handle = historyId(old.id)
      const updated = await replaceMarking(handle.id, draft)
      manager.pushHistory({
        type: 'directional_marking', description: '修改导向标线',
        undo: async () => { await replaceMarking(handle.id, old) },
        redo: async () => { await replaceMarking(handle.id, updated) },
      })
    } else {
      const created = await createDirectionalMarking(draft)
      const handle = historyId(created.id)
      rememberMarking(created)
      await selectAnnotation({ kind: 'directional-marking', id: created.id })
      manager.pushHistory({
        type: 'directional_marking', description: '新增导向标线',
        undo: () => eraseMarking(handle.id),
        redo: () => restoreMarking(handle, created),
      })
    }
  } catch (error) {
    markingError.value = error instanceof Error ? error.message : '保存标线失败'
  } finally {
    markingBusy.value = false
  }
}

async function removeMarking() {
  const current = selectedAnnotation.value
  const manager = drawingManagerRef.value
  if (current?.kind !== 'directional-marking' || !manager || markingBusy.value) return
  const marking = markings.value.find(item => item.id === current.id)
  if (!marking) return
  try {
    await ElMessageBox.confirm(`删除导向标线 #${marking.id}？`, '确认删除', { type: 'warning' })
  } catch {
    return
  }
  markingBusy.value = true
  try {
    const handle = historyId(marking.id)
    await eraseMarking(handle.id)
    manager.pushHistory({
      type: 'directional_marking', description: '删除导向标线',
      undo: () => restoreMarking(handle, marking),
      redo: () => eraseMarking(handle.id),
    })
  } catch (error) {
    markingError.value = error instanceof Error ? error.message : '删除标线失败'
  } finally {
    markingBusy.value = false
  }
}

function initPotree() {
  initError.value = ''
  if (!potreeContainer.value) {
    initError.value = '容器未就绪'
    return
  }

  const Potree = getPotree()
  if (!Potree) {
    initError.value = 'Potree 库未加载(检查 /potree/potree.js 是否 200 且非空)'
    ElMessage.error(initError.value)
    return
  }
  if (typeof Potree.Viewer !== 'function') {
    initError.value = 'Potree.Viewer 不是函数,可能 jQuery 未加载'
    ElMessage.error(initError.value)
    return
  }

  try {
    viewer = new Potree.Viewer(potreeContainer.value)
    applyViewMode = createViewModeController(viewer, Potree.CameraMode)
    applyViewMode(viewMode.value)
    viewer.setEDLEnabled(true)
    viewer.setEDLRadius(1.0)
    viewer.setEDLStrength(0.4)
    viewer.setPointBudget(2_000_000)
    viewer.setBackground('gradient')
    originalClassifications = viewer.classifications
    viewer.addEventListener('update', updateCloudClassification)

    // Potree 1.8 默认导航: 左键旋转, 右键平移, 滚轮缩放
    // 绘制模式下 DrawingManager 会拦截左键 click 放置锚点,
    // 右键拖拽平移和滚轮缩放保持可用

    viewer.loadGUI((() => {
      const toggle = document.querySelector('#potree_sidebar_container')
      if (toggle) (toggle as HTMLElement).style.display = 'none'
    }))
    console.log('[Lanelet Editor] Potree Viewer 初始化成功')

    // 将 viewer 暴露给子组件
    viewerRef.value = markRaw(viewer)

    // 初始化绘制管理器
    // three.js 可能还在异步加载中,等待最多 3 秒
    const initDrawing = (retry = 0) => {
      const THREE = getTHREE()
      if (!THREE) {
        if (retry < 30) {
          setTimeout(() => initDrawing(retry + 1), 100)
        } else {
          ElMessage.warning('THREE 库未加载,LineString 绘制功能不可用')
          console.error('[Lanelet Editor] THREE 加载超时,DrawingManager 未初始化')
        }
        return
      }
      const dm = markRaw(new DrawingManager(viewer, THREE))
      dm.lineIdMap = lineIdMap
      dm.setVectorVisibility(vectorsVisible.value)
      dm.onAnnotationSelected = selectOnCanvas
      dm.onLineDeleted = async (id) => {
        const backendId = lineIdMap.get(id)
        if (backendId !== undefined) await deleteLinestring(backendId)
        onLineDeleted(id, true)
        lineStringPanel.value?.forgetLine(id)
      }
      drawingManagerRef.value = dm
      referenceScene = new ReferenceLayerScene(viewer, THREE, (id, reason) => { referenceStatus[id] = reason })
      viewer.addEventListener('update', updateReferences)
      // 实时鼠标坐标显示(绘制/非绘制模式下均生效)
      drawingManagerRef.value.onMouseMove = (pos: MousePos | null) => {
        mousePos.value = pos
      }
      drawingManagerRef.value.onCollision = (msg: string) => {
        ElMessage.warning(msg)
      }
      // 撤销/重做回调: 更新按钮状态
      drawingManagerRef.value.onHistoryChanged = () => {
        canUndo.value = drawingManagerRef.value?.canUndo ?? false
        canRedo.value = drawingManagerRef.value?.canRedo ?? false
      }
      dm.onHistoryError = error => ElMessage.error(error instanceof Error ? error.message : '历史操作失败')
      // 同步当前吸附设置到 DrawingManager
      dm.setSnapEnabled(snapEnabled.value)
      dm.setSnapThreshold(snapThreshold.value)
      // 注册全局键盘快捷键
      window.addEventListener('keydown', handleGlobalKeyDown, true)
      console.log('[Lanelet Editor] DrawingManager 初始化成功')

      // 检查后端是否有已保存的地图,自动加载
      getMapInfo().then(async (info) => {
        try {
          if (info.map_exists) {
            ElMessage.info(`检测到已保存的地图(${info.linestring_count} 线段, ${info.lanelet_count} Lanelet),正在恢复...`)
            await refreshAllFromBackend()
          }
        } catch (e) {
          console.warn('[MapView] 自动加载地图失败:', e)
          ElMessage.warning('自动恢复地图失败,可点击"加载地图"手动恢复')
        }
      }).catch((e) => {
        console.warn('[MapView] 获取地图信息失败:', e)
        ElMessage.warning('自动恢复地图失败,可点击"加载地图"手动恢复')
      })
    }
    initDrawing()
  } catch (err) {
    initError.value = 'Potree 初始化异常: ' + (err as Error).message
    ElMessage.error(initError.value)
    console.error('[Lanelet Editor] Potree init error:', err)
  }
}

// ---------------- 标注视图模式控制 ----------------

/** 撤销 */
function handleUndo(): void {
  if (undoDisabled.value) return
  if (sketchMode.value) {
    sketch.undo()
    return
  }
  const manager = drawingManagerRef.value
  if (manager?.getIsDrawing()) manager.undoLastPoint()
  else void manager?.undo()
}

/** 重做 */
async function showSmoothing() {
  if (!canSmooth.value || mapEditBusy.value || vertexEditing.value) return
  await openInspectorPage('elements')
  await nextTick()
  inspectorBody.value?.scrollTo({ top: 0 })
  smoothingPanel.value?.show()
}

function handleRedo(): void {
  if (!mapEditBusy.value && !sketchMode.value && !vertexEditing.value) void drawingManagerRef.value?.redo()
}

/** 全局键盘快捷键: Ctrl+Z 撤销, Ctrl+Y / Ctrl+Shift+Z 重做, Ctrl+S 保存(非绘制模式) */
function handleGlobalKeyDown(e: KeyboardEvent): void {
  const target = e.target
  if (e.defaultPrevented || (target instanceof Element && target.closest(
    'input, textarea, select, [contenteditable], [role="menu"], [role="dialog"], .tool-content, .workspace-toolbar'
  ))) return
  if (laneletAction.value?.committing || featureInspector.value?.busy) return
  if (sketchMode.value) {
    if (e.key === 'Escape' && !mapEditBusy.value) {
      e.preventDefault()
      finishSketch()
    } else if (e.key === 'Enter' && sketchMode.value === 'polygon' && !polygonRing.value.length &&
               !(target instanceof Element && target.closest('button, summary'))) {
      e.preventDefault()
      sketch.complete()
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey) {
      e.preventDefault()
      handleUndo()
    }
    return
  }
  if (drawingManagerRef.value?.getIsDrawing()) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault()
      e.stopImmediatePropagation()
      handleUndo()
    }
    return
  }
  if (vertexEditing.value) {
    if (e.key === 'Escape' && !vertexSaving.value) vertex.cancel()
    return
  }
  if (e.key === 'Delete' && !e.repeat && !e.isComposing && !e.ctrlKey && !e.metaKey && !e.altKey
      && target instanceof Element && !!target.closest('.potree-view') && canDeleteSelection.value) {
    e.preventDefault()
    void removeSelection()
    return
  }
  if (e.key === 'Escape') void selectAnnotation(null)
  if (e.ctrlKey || e.metaKey) {
    const key = e.key.toLowerCase()
    if (key === 'z' && !e.shiftKey) {
      e.preventDefault()
      handleUndo()
    } else if (key === 'y' || (key === 'z' && e.shiftKey)) {
      e.preventDefault()
      handleRedo()
    } else if (key === 's') {
      e.preventDefault()
      handleSaveMap()
    }
  }
}

/** 切换"仅看标注"模式:隐藏/显示点云 */
function toggleAnnotationOnly(): void {
  annotationOnlyMode.value = !annotationOnlyMode.value
  const v = viewerRef.value
  if (!v) return
  // 只隐藏点云对象,不隐藏整个场景(标注也挂在同一个场景上)
  for (const pc of (v.scene?.pointclouds ?? [])) {
    pc.visible = !annotationOnlyMode.value
  }
  ElMessage.info(annotationOnlyMode.value ? '已隐藏点云' : '已显示点云')
}

/** 切换点云合成后的标注叠加显示。 */
function toggleAnnotationOnTop(): void {
  annotationOnTop.value = !annotationOnTop.value
  const dm = drawingManagerRef.value
  if (dm) {
    dm.setAnnotationOnTop(annotationOnTop.value)
  }
  ElMessage.info(annotationOnTop.value ? '标注已置顶(穿透点云显示)' : '标注恢复深度渲染')
}

async function loadPointcloud(pc: PointCloudItem, reload = false) {
  const Potree = getPotree()
  if (!viewer || !Potree) {
    ElMessage.error('Potree 未初始化: ' + (initError.value || '未知原因'))
    return
  }
  if (!reload && activePointcloud.value?.name === pc.name && activePointcloud.value.url === pc.url) {
    ++cloudLoadVersion
    await selectAnnotation(null)
    return
  }
  const version = ++cloudLoadVersion
  try {
    // The file API serves Potree 2.0 metadata for both current and older clouds.
    // The loader promise surfaces fetch errors and lets the current cloud stay visible until replacement.
    const { geometry } = await Potree.OctreeLoader.load(pc.url)
    if (version !== cloudLoadVersion || !viewer) return
    const cloud = new Potree.PointCloudOctree(geometry)
    cloud.name = pc.name
    cloud.visible = !annotationOnlyMode.value
    const range = cloud.getAttribute('position')?.range
    const minZ = range?.[0]?.[2]
    const maxZ = range?.[1]?.[2]
    if (Number.isFinite(maxZ - minZ) && minZ <= maxZ) {
      cloud.material.elevationRange = minZ === maxZ ? [minZ - 0.01, maxZ + 0.01] : [minZ, maxZ]
    }
    const intensity = pc.attributes?.intensity
    const scalar = intensity && cloud.getAttribute(intensity.name)
    if (intensity && intensity.name !== 'intensity' && scalar?.type.size <= 4) {
      // Potree's extra-attribute renderer assumes normalized storage. Its
      // worker leaves 32-bit scalar attributes in their original units.
      scalar.initialRange = [0, 1]
    }
    for (const previous of viewer.scene.pointclouds.splice(0)) {
      previous.visible = false
      viewer.scene.scenePointCloud.remove(previous)
      requestAnimationFrame(() => previous.material.dispose())
    }
    cloudColor.value = defaultCloudColor(pc.attributes ?? {})
    intensityRange.value = [...(pc.attributes?.intensity?.range ?? [0, 1])]
    cloudGamma.value = 1
    groundLabels.value = cloudMappings.get(pc.url) ?? null
    groundFilter.value = 'all'
    activePointcloud.value = pc
    viewer.scene.addPointCloud(cloud)
    updateCloudDisplay()
    updateGroundFilter()
    fitWorkspace()
    drawingManagerRef.value?.notifyPointcloudChanged()
    ElMessage.success(`已加载 ${pc.name}`)
  } catch (err) {
    if (version !== cloudLoadVersion || !viewer) return
    cloudLoadError.value = `点云 ${pc.name} 加载失败，请恢复原绑定资源`
    ElMessage.error('加载失败: ' + (err as Error).message)
    console.error('[Lanelet Editor] loadPointCloud error:', err)
  }
}

function updateCloudDisplay() {
  const cloud = viewer?.scene.pointclouds[0]
  if (!cloud || !activePointcloud.value) return
  const attributes = activePointcloud.value.attributes ?? {}
  applyCloudDisplay(
    cloud.material, attributes, cloudColor.value,
    intensityRange.value, pointSize.value, getPotree().PointSizeType.FIXED, cloudGamma.value, cloudOpacity.value,
  )
  cloud.laneletAlphaScale = cloudColor.value === 'original' ? attributes.alpha?.scale ?? 0 : 0
  const needsTransparency = !!cloud.laneletAlphaScale || cloudOpacity.value < 1
  if (needsTransparency && !previousRenderer) {
    previousRenderer = { edl: viewer.getEDLEnabled(), hq: viewer.useHQ }
    viewer.setEDLEnabled(false)
    viewer.useHQ = false
  } else if (!needsTransparency && previousRenderer) {
    viewer.setEDLEnabled(previousRenderer.edl)
    viewer.useHQ = previousRenderer.hq
    previousRenderer = null
  }
}

watch([pointSize, cloudColor, intensityRange, cloudGamma, cloudOpacity], updateCloudDisplay)

function updateGroundLabels(labels: GroundLabels | null) {
  const cloud = activePointcloud.value
  if (!cloud) return
  if (labels) cloudMappings.set(cloud.url, labels)
  else cloudMappings.delete(cloud.url)
  groundLabels.value = labels
  if (!labels) groundFilter.value = 'all'
}

function updateGroundFilter() {
  const cloud = viewer?.scene.pointclouds[0]
  if (!cloud) return
  const supportsLabels = activePointcloud.value?.attributes?.label !== undefined
  const filter = supportsLabels && groundLabels.value ? groundFilter.value : 'all'
  const values = supportsLabels ? groundClassifications(filter) : originalClassifications
  viewer.setClassifications(values)
  cloud.material.classification = values
  cloud.material.recomputeClassification()
  updateCloudClassification()
}

function updateCloudClassification() {
  const cloud = viewer?.scene.pointclouds[0]
  const label = activePointcloud.value?.attributes?.label
  if (cloud && label) classifyVisibleNodes(cloud, label.name, groundLabels.value ?? emptyLabels)
}

watch([groundLabels, groundFilter], updateGroundFilter)

async function refreshPointclouds() {
  loading.value = true
  try {
    pointclouds.value = await listPointclouds()
  } catch (e: any) {
    ElMessage.error('刷新点云列表失败: ' + (e?.response?.data?.detail || e?.message || '网络异常'))
  } finally {
    loading.value = false
  }
}

// ---------------- LineStringPanel 事件处理 ----------------

function onLineFinished(
  coords: number[], type: string, subtype: string, internalId: number, laneletId?: number, selectAfterSave = false,
) {
  const defaultRole = type === 'road_border' ? 'road' : ['line_thin', 'line_thick'].includes(type) ? 'lane' : ''
  const role = createdLineRoles.get(internalId) ?? defaultRole
  createdLineRoles.set(internalId, role)
  const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
  void persistLine(internalId, {
    coords, attrs: { type, subtype, ...(role ? { boundary_roles: role } : {}) },
    laneletId, requestId, selectAfterSave, message: '',
  })
}

async function persistLine(internalId: number, line: LineSave) {
  const selectionAtSave = selectionVersion
  const toolAtSave = toolSelectionVersion
  pendingLineSaves.value++
  let savedId: number
  try {
    const result = await createLinestring(line.coords, line.attrs, line.laneletId, line.requestId)
    savedId = result.id
  } catch (error) {
    const message = error instanceof Error ? error.message : '提交失败'
    lineSaveFailures.set(internalId, { ...line, message })
    ElMessage.warning('线段尚未保存，可在画布提示中重试')
    return
  } finally {
    pendingLineSaves.value--
  }
  lineSaveFailures.delete(internalId)
  const { type, subtype, boundary_roles: roles } = line.attrs
  lineIdMap.set(internalId, savedId)
  rememberLineLayer(savedId, type, roles)
  drawingManagerRef.value?.refreshLayerVisibility()
  linestringsForLanelet.value.push({ id: savedId, type, subtype, pointCount: Math.floor(line.coords.length / 3) })
  if (line.selectAfterSave && selectionVersion === selectionAtSave && toolSelectionVersion === toolAtSave) {
    drawingTool.value = 'select'
    void selectAnnotation({ kind: 'line', id: savedId })
  }
}

function retryLineSave(internalId: number) {
  const line = lineSaveFailures.get(internalId)
  if (line && !pendingLineSaves.value) void persistLine(internalId, line)
}

/** 线段删除:同步删除后端数据 */
function onLineDeleted(internalId: number, persisted = false) {
  lineSaveFailures.delete(internalId)
  const selectedId = lineIdMap.get(internalId)
  if (selectedId !== undefined) clearIfSelected({ kind: 'line', id: selectedId })
  const backendId = lineIdMap.get(internalId)
  lineIdMap.delete(internalId)
  if (backendId === undefined) return
  lineLayerIds.delete(backendId)
  // 从 LaneletPanel 可用边界列表中移除
  linestringsForLanelet.value = linestringsForLanelet.value.filter(l => l.id !== backendId)
  if (!persisted) deleteLinestring(backendId).catch((e) => {
    console.warn('[Lanelet Editor] 后端删除线段失败:', e)
    ElMessage.warning(`线段 #${backendId} 后端删除失败,刷新后可能重现`)
  })
}

function onLineSelected(internalId: number): void {
  const id = lineIdMap.get(internalId)
  if (id !== undefined) void selectAnnotation({ kind: 'line', id })
}

function updateLineList(backendId: number, type: string, subtype: string) {
  const line = linestringsForLanelet.value.find(l => l.id === backendId)
  if (line) {
    line.type = type
    line.subtype = subtype
  }
}

/** 批量类型编辑也刷新当前对象。 */
async function onLineUpdated(internalId: number, type: string, subtype: string) {
  const backendId = lineIdMap.get(internalId)
  if (backendId === undefined) return
  updateLineList(backendId, type, subtype)
  try {
    const line = await getLinestring(backendId)
    rememberLineLayer(backendId, type, line.attrs.boundary_roles)
    if (selectedAnnotation.value?.kind === 'line' && selectedAnnotation.value.id === backendId) await refreshSelectedDetail()
  } catch (error) {
    ElMessage.warning(error instanceof Error ? error.message : '图层更新失败')
  }
}

// ---------------- LaneletPanel 事件处理 ----------------

/** Lanelet 创建成功 */
function onLaneletCreated(id: number) {
  laneCount.value++
  drawingManagerRef.value?.refreshLayerVisibility()
  if (connectivityActive.value) void refreshConnectivityOverlay()
  console.log('[Lanelet Editor] Lanelet created:', id)
}

/** Lanelet 删除 */
function onLaneletDeleted(id: number) {
  laneCount.value = Math.max(0, laneCount.value - 1)
  clearIfSelected({ kind: 'lanelet', id })
  if (connectivityActive.value) void refreshConnectivityOverlay()
}

/** Lanelet 选中变化(用于状态栏显示) */
function onLaneletSelected(id: number | null) {
  if (id !== null) void selectAnnotation({ kind: 'lanelet', id })
  else if (selectedAnnotation.value?.kind === 'lanelet') void selectAnnotation(null)
}

function onLaneletUpdated(previousId: number, id: number) {
  if (selectedAnnotation.value?.kind === 'lanelet' && selectedAnnotation.value.id === previousId) {
    void selectAnnotation({ kind: 'lanelet', id })
  }
  if (connectivityActive.value) void refreshConnectivityOverlay()
}

// ---------------- TrafficLightPanel 事件处理 ----------------

function onTrafficLightCreated(id: number) {
  lightCount.value++
  drawingManagerRef.value?.refreshLayerVisibility()
  console.log('[Lanelet Editor] TrafficLight 已创建:', id)
}

function onTrafficLightState(id: number, state: string) {
  if (selectedAnnotation.value?.kind === 'traffic-light' && selectedAnnotation.value.id === id && selectedDetail.value) {
    selectedDetail.value = { ...selectedDetail.value, attrs: { ...selectedDetail.value.attrs, state } }
  }
}

function onTrafficLightDeleted(id: number) {
  lightCount.value = Math.max(0, lightCount.value - 1)
  clearIfSelected({ kind: 'traffic-light', id })
  console.log('[Lanelet Editor] TrafficLight 已删除:', id)
}

// ---------------- RegulatoryPanel 事件处理 ----------------

function onRegulatoryCreated(id: number) {
  console.log('[Lanelet Editor] RegulatoryElement 已创建:', id)
}

function onRegulatoryDeleted(id: number) {
  clearIfSelected({ kind: 'regulatory', id })
  console.log('[Lanelet Editor] RegulatoryElement 已删除:', id)
}

function onRegulatoryUpdated(id: number) {
  if (selectedAnnotation.value?.kind === 'regulatory' && selectedAnnotation.value.id === id) {
    void selectAnnotation({ kind: 'regulatory', id })
  }
  // RE 更新后刷新相关可视化(如果需要)
  console.log('[Lanelet Editor] RegulatoryElement 已更新:', id)
}

// ---------------- 校验 ----------------

/** 运行拓扑校验 */
async function runTopologyValidation(): Promise<void> {
  validationOpen.value = true
  inspectorPage.value = 'validation'
  topoValidating.value = true
  try {
    const res = await validateTopology()
    topoResult.value = res
    if (res.length === 0) {
      ElMessage.success('拓扑校验通过,未发现问题')
    } else {
      ElMessage.warning(`拓扑校验发现 ${res.length} 个问题`)
    }
  } catch (e: any) {
    console.error('[Lanelet Editor] 拓扑校验失败:', e)
    ElMessage.error('拓扑校验失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    topoValidating.value = false
  }
}

/** 运行几何校验 */
async function runGeometryValidation(): Promise<void> {
  validationOpen.value = true
  inspectorPage.value = 'validation'
  geoValidating.value = true
  try {
    const res = await validateGeometry()
    geoResult.value = res
    if (res.length === 0) {
      ElMessage.success('几何校验通过,未发现问题')
    } else {
      ElMessage.warning(`几何校验发现 ${res.length} 个问题`)
    }
  } catch (e: any) {
    console.error('[Lanelet Editor] 几何校验失败:', e)
    ElMessage.error('几何校验失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    geoValidating.value = false
  }
}

/** 问题类型 -> el-tag type */
function issueTagType(type: string): 'danger' | 'warning' | 'info' {
  switch (type) {
    case 'overlap':
    case 'boundary_cross':
    case 'direction_conflict':
      return 'danger'
    case 'isolated':
    case 'dangling':
    case 'self_intersect':
    case 'gap':
      return 'warning'
    default:
      return 'info'
  }
}

/** 问题类型中文标签 */
function issueTypeLabel(type: string): string {
  switch (type) {
    case 'isolated': return '孤立'
    case 'dangling': return '断头'
    case 'direction_conflict': return '方向冲突'
    case 'gap': return '空间间隙'
    case 'overlap': return '重叠'
    case 'self_intersect': return '自相交'
    case 'boundary_cross': return '边界交叉'
    default: return type
  }
}

function focusOnIssue(issue: TopologyIssue) {
  if (issue.lanelet_id !== undefined && issue.lanelet_id !== null) {
    void locateIssue({ kind: 'lanelet', id: issue.lanelet_id })
  }
}

function focusOnGeometryIssue(issue: GeometryIssue) {
  if (issue.id !== undefined && issue.id !== null) {
    void locateIssue({ kind: issue.type === 'boundary_cross' ? 'lanelet' : 'line', id: issue.id })
  }
}

async function locateIssue(target: AnnotationSelection) {
  await selectAnnotation(target)
  const selected = selectedAnnotation.value
  const paths = selectedDetail.value?.paths
  if (!paths || selected?.id !== target.id || selected.kind !== target.kind) return
  focusPaths(paths)
}

function focusPaths(paths: AnnotationDetail['paths']) {
  const THREE = getTHREE()
  if (!THREE) return
  const bounds = new THREE.Box3()
  for (const { coords } of paths) {
    for (let i = 0; i + 2 < coords.length; i += 3) {
      bounds.expandByPoint(new THREE.Vector3(coords[i], coords[i + 1], coords[i + 2]))
    }
  }
  zoomToBounds(bounds)
}

/** 保存地图(所有标注到 JSON) */
async function handleSaveMap() {
  if (mapEditBusy.value) return
  savingMap.value = true
  try {
    const res = await saveMapAll()
    ElMessage.success(`已保存: ${res.linestring_count} 条线段 + ${res.lanelet_count} 个 Lanelet`)
  } catch (e: any) {
    ElMessage.error('保存失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    savingMap.value = false
  }
}

/** 加载地图(从 JSON 恢复所有标注) */
async function handleLoadMap() {
  if (mapEditBusy.value) return
  try {
    await ElMessageBox.confirm(
      hasPolygonDraft.value ? '加载会丢弃未保存的多边形草稿并替换当前标注。' :
        '加载将覆盖当前所有标注,未保存的内容将丢失。是否继续?',
      '加载地图确认',
      { confirmButtonText: '加载', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return  // 用户取消
  }
  if (mapEditBusy.value) return
  loadingMap.value = true
  try {
    const res = await loadMapAll()
    ElMessage.success(`已加载: ${res.linestring_count ?? 0} 条线段 + ${res.lanelet_count ?? 0} 个 Lanelet`)

    await refreshReplacedMap()
  } catch (e: any) {
    ElMessage.error('加载失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    loadingMap.value = false
  }
}

async function refreshReplacedMap() {
  setPointSelection(false)
  rememberedInternalIds.clear()
  vertex.cancel()
  lineSaveFailures.clear()
  createdLineRoles.clear()
  finishSketch()
  stopDrawingInteraction()
  void selectAnnotation(null)
  if (inspectorPage.value === 'validation') inspectorPage.value = 'elements'
  validationOpen.value = false
  topoResult.value = null
  geoResult.value = null
  drawingManagerRef.value?.clearAll()
  for (const feature of hdFeatures.value) drawingManagerRef.value?.removeHdFeature(feature.id)
  markings.value = []
  hdFeatures.value = []
  markingHistoryIds.clear()
  await Promise.all([
    refreshAllFromBackend(), loadReferenceLayers(),
    trafficLightPanel.value?.reload(), regulatoryPanel.value?.reload(),
  ])
}

async function afterMapImport(backup: string | null) {
  exchangeMode.value = null
  loadingMap.value = true
  try {
    await refreshReplacedMap()
    fitWorkspace()
    ElMessage.success('已替换并保存当前地图')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '刷新地图失败')
  } finally { loadingMap.value = false }
  if (backup) {
    try { await downloadMapImportBackup(backup) }
    catch { ElMessage.error(`地图已备份，但下载失败。备份编号 ${backup}`) }
  }
}

async function afterTrajectoryImport(id: string) {
  exchangeMode.value = null
  layerVisibility[id] = true
  await loadReferenceLayers()
  void openInspectorPage('layers')
  ElMessage.success('轨迹已保存为参考图层')
}

async function handleExportConfig() {
  try {
    if (!(await getOrigin()).confirmed) {
      try {
        await ElMessageBox.confirm('导出前请先确认项目坐标和原点。', '导出 Map Config',
          { confirmButtonText: '打开坐标设置', cancelButtonText: '取消', type: 'warning' })
      } catch { return }
      runWorkspaceCommand('origin')
      return
    }
    await downloadMapConfig(layerVisibility, gridZoom.value, showMeshIds.value)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '导出地图配置失败')
  }
}

/** 从后端刷新所有标注到前端 */
async function refreshAllFromBackend(reconcile = false) {
  const dm = drawingManagerRef.value
  if (!dm) return

  // 加载 LineString
  try {
    const lines = await listLinestrings()
    if (reconcile) {
      const liveIds = new Set(lines.map(line => line.id))
      for (const [internalId, backendId] of lineIdMap) {
        rememberedInternalIds.set(backendId, internalId)
        if (liveIds.has(backendId)) continue
        dm.removeFinishedLine(internalId, false)
        lineIdMap.delete(internalId)
      }
    } else {
      lineIdMap.clear()
    }
    const internalIds = new Map([...lineIdMap].map(([internal, backend]) => [backend, internal]))
    lineLayerIds.clear()
    const boundaries: LineStringForLanelet[] = []
    const restoredLines: LineStringForLanelet[] = []
    for (const line of lines) {
      if (line.coords && line.coords.length >= 6) {
        const currentInternal = internalIds.get(line.id)
        let internalId = currentInternal ?? -1
        if (currentInternal === undefined) {
          internalId = dm.addFinishedLine(line.coords, line.type, line.subtype, rememberedInternalIds.get(line.id))
        } else {
          dm.updateBoundaryGeometry(line.id, line.coords)
          dm.updateLineType(currentInternal, line.type, line.subtype)
        }
        if (internalId < 0) continue
        lineIdMap.set(internalId, line.id)
        rememberLineLayer(line.id, line.type, line.attributes?.boundary_roles)
        const entry = { type: line.type, subtype: line.subtype, pointCount: Math.floor(line.coords.length / 3) }
        boundaries.push({ id: line.id, ...entry })
        restoredLines.push({ id: internalId, ...entry })
      }
    }
    linestringsForLanelet.value = boundaries
    lineStringPanel.value?.restoreLines(restoredLines)
    if (!reconcile) ElMessage.info(`已恢复 ${lines.length} 条线段`)
  } catch (e) {
    if (reconcile) throw e
    console.warn('[MapView] 加载线段失败:', e)
  }

  // 加载 Lanelet
  try {
    const laneletsData = await listLaneletsWithGeometry()
    if (reconcile) dm.clearAllLaneletMeshes()
    laneCount.value = laneletsData.length
    laneletPanel.value?.restoreLanelets(laneletsData)
    for (const ll of laneletsData) {
      if (ll.left_coords && ll.right_coords) {
        const dir = (ll.attrs?.direction === 'backward' ? 'backward' : 'forward') as 'forward' | 'backward'
        dm.addLaneletMesh(ll.id, ll.left_coords, ll.right_coords, 0x00cc00, dir)
        dm.setLaneletCenterline(ll.id, ll.centerline?.coords)
      }
    }
    if (!reconcile) ElMessage.info(`已恢复 ${laneletsData.length} 个 Lanelet`)
  } catch (e) {
    if (reconcile) throw e
    console.warn('[MapView] 加载 Lanelet 失败:', e)
  }
  try {
    const savedMarkings = await listDirectionalMarkings()
    if (reconcile) {
      const ids = new Set(savedMarkings.map(item => item.id))
      for (const item of markings.value) if (!ids.has(item.id)) dm.removeDirectionalMarking(item.id)
      markings.value = []
    }
    for (const marking of savedMarkings) rememberMarking(marking)
  } catch (error) {
    console.warn('[MapView] 加载导向标线失败:', error)
  }
  try {
    const features = await listHdFeatures()
    if (reconcile) {
      const ids = new Set(features.map(item => item.id))
      for (const item of hdFeatures.value) if (!ids.has(item.id)) dm.removeHdFeature(item.id)
    }
    hdFeatures.value = features
    for (const feature of features) dm.setHdFeature(feature)
  } catch (error) {
    console.warn('[MapView] 加载道路要素失败:', error)
  }
  await refreshNativeSelectionGeometry().catch(error => {
    if (reconcile) throw error
    console.warn('[MapView] 加载原生要素失败:', error)
  })
  dm.refreshLayerVisibility()
}

watch(inspectorPage, () => inspectorBody.value?.scrollTo({ top: 0 }), { flush: 'post' })

// 吸附设置变化时同步到 DrawingManager
watch([snapEnabled, snapThreshold], () => {
  const dm = drawingManagerRef.value
  if (!dm) return
  dm.setSnapEnabled(snapEnabled.value)
  dm.setSnapThreshold(snapThreshold.value)
})

onMounted(async () => {
  initPotree()
  await Promise.all([refreshPointclouds(), loadReferenceLayers()])
  if (props.initialPointcloud) {
    const bound = pointclouds.value.find(item => item.name === props.initialPointcloud)
    if (bound) await loadPointcloud(bound)
    else cloudLoadError.value = `项目点云 ${props.initialPointcloud} 未就绪，请恢复原绑定资源`
  }
})

onBeforeUnmount(() => {
  ++cloudLoadVersion
  viewer?.removeEventListener('update', updateReferences)
  referenceScene?.dispose()
  viewer?.removeEventListener('update', updateCloudClassification)
  window.removeEventListener('keydown', handleGlobalKeyDown, true)
  drawingManagerRef.value?.dispose()
  drawingManagerRef.value = null
  if (viewer?.renderer) {
    viewer.renderer.setAnimationLoop(null)
    viewer.renderer.dispose()
  }
  viewer = null
  viewerRef.value = null
})
</script>

<style scoped>
.vertex-editor { display: grid; gap: 6px; margin: 10px 0; padding: 8px; border: 1px solid var(--workspace-border); border-radius: 6px; font-size: 12px; }
.vertex-editor p { margin: 0; }
.vertex-editor [role="alert"] { color: var(--el-color-danger); }
.vertex-coordinates { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.vertex-coordinates label { display: grid; gap: 4px; }
.vertex-coordinates input { width: 100%; padding: 4px; border: 1px solid var(--workspace-border); border-radius: 4px; font: inherit; }
.centerline-errors { max-height: 45vh; padding-left: 22px; overflow: auto; }
.line-draft-target { position: absolute; z-index: 3; left: 12px; bottom: 12px; display: grid; gap: 6px; max-width: calc(100% - 24px); }
.line-draft { display: grid; gap: 6px; padding: 8px 10px; background: var(--workspace-panel);
  border: 1px solid var(--workspace-border); border-radius: 6px; font-size: 12px; }
.line-draft small { color: var(--workspace-muted); }
.line-draft-target:empty { display: none; }
.viewport-controls {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(6px);
  border: 1px solid var(--workspace-border);
  border-radius: 8px;
  box-shadow: var(--workspace-shadow, 0 2px 8px rgba(15, 30, 50, 0.08));
}
.viewport-group { display: inline-flex; align-items: center; gap: 3px; }
.viewport-divider { width: 1px; height: 18px; background: var(--workspace-border); }
.viewport-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 28px;
  padding: 0 7px;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: #1d2c3e;
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.viewport-btn:hover:enabled { background: var(--workspace-hover, #f0f4fa); border-color: var(--workspace-border); color: var(--workspace-accent); }
.viewport-btn[aria-pressed='true'] { background: var(--workspace-active); color: var(--workspace-accent); border-color: var(--workspace-accent); }
.viewport-btn:disabled { color: var(--el-text-color-disabled); cursor: default; }
.connectivity-legend {
  position: absolute;
  top: 56px;
  right: 12px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 5px 10px;
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(6px);
  border: 1px solid var(--workspace-border);
  border-radius: 7px;
  box-shadow: var(--workspace-shadow, 0 2px 8px rgba(15, 30, 50, 0.08));
  font-size: 12px;
}
.conn-item { display: inline-flex; align-items: center; gap: 5px; font-weight: 550; }
.conn-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.conn-ok { color: #166534; }
.conn-ok .conn-dot { background: #22c55e; }
.conn-bad { color: #991b1b; }
.conn-bad .conn-dot { background: #ef4444; }
.conn-close {
  border: 0; background: transparent; color: var(--workspace-accent);
  font: inherit; font-size: 12px; cursor: pointer; padding: 0 2px;
}
.conn-close:hover { text-decoration: underline; }
.object-actions { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.object-actions :deep(.el-button + .el-button) { margin-left: 0; }
.measurement-overlay {
  display: grid;
  gap: 5px;
  position: absolute;
  bottom: 12px;
  left: 12px;
  z-index: 2;
  width: max-content;
  max-width: calc(100% - 24px);
  padding: 10px;
  border: 1px solid var(--workspace-border);
  border-radius: 6px;
  background: var(--workspace-panel);
  color: #1d2c3e;
  font-size: 12px;
}
.measurement-overlay output { color: var(--workspace-accent); font-weight: 700; }
.measurement-overlay ol { max-height: 110px; overflow: auto; padding-left: 20px; }
.sketch-actions, .selection-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.sketch-actions :deep(.el-button + .el-button) { margin-left: 0; }
.polygon-tools, .multi-selection { display: grid; gap: 8px; padding: 7px 0; font-size: 12px; }
.polygon-tools select { display: block; width: 100%; margin-top: 4px; padding: 4px; color: inherit; }
.polygon-tools [role='alert'] { color: var(--el-color-danger); }
.multi-selection ol { max-height: 145px; overflow: auto; padding-left: 23px; }
.multi-selection li { padding: 1px 0; }
.multi-selection li button { margin-left: 6px; }
.feature-layer-select { display: grid; gap: 6px; margin-bottom: 10px; font-size: 12px; }
.speed-query { display: grid; gap: 6px; margin: 0 0 12px; font-size: 12px; }
.boundary-roles label { display: flex; align-items: center; gap: 6px; }
.speed-query label { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }
.speed-query summary { margin-bottom: 6px; cursor: pointer; }
.speed-query input, .speed-query select {
  width: 80px; color: var(--el-text-color-primary); background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color);
}
.marking-tools { display: grid; gap: 8px; font-size: 12px; }
.marking-tools > button:not(.el-button) {
  padding: 5px 8px; text-align: left; color: var(--el-text-color-primary);
  background: var(--workspace-panel); border: 1px solid var(--workspace-border); border-radius: 4px; cursor: pointer;
}
.marking-tools > button[aria-pressed="true"] {
  border-color: var(--workspace-accent); color: var(--workspace-accent); background: var(--workspace-active);
}

.map-container {
  width: 100%;
  height: 100%;
  display: grid;
  grid-template-columns: 46px minmax(0, 1fr) clamp(300px, 27vw, 400px);
  grid-template-rows: auto minmax(0, 1fr);
  grid-template-areas:
    'toolbar toolbar toolbar'
    'sidebar viewport inspector';
  background: var(--workspace-panel);
}

.map-container > :first-child { grid-area: toolbar; }

.potree-view {
  grid-area: viewport;
  min-width: 0;
  position: relative;
  overflow: hidden;
  background: var(--workspace-panel);
}

.sidebar {
  grid-area: sidebar;
  min-height: 0;
  overflow: auto;
  padding: 8px 0;
  scrollbar-width: thin;
  border-right: 1px solid var(--workspace-border);
}

.detail-panel {
  grid-area: inspector;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-left: 1px solid var(--workspace-border);
}

.inspector-header {
  padding: 13px 12px 0;
  border-bottom: 1px solid var(--workspace-border);
}

.inspector-header h2 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 650;
}

.inspector-tabs {
  display: flex;
  gap: 4px;
}
.inspector-tabs button {
  min-width: 0;
  padding: 6px 10px;
  background: transparent;
  color: var(--workspace-muted);
  border: 0;
  border-bottom: 2px solid transparent;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.inspector-tabs button:hover,
.inspector-tabs button[aria-pressed='true'] { color: var(--workspace-accent); }
.inspector-tabs button[aria-pressed='true'] {
  border-bottom-color: var(--workspace-accent); background: var(--workspace-active);
}
.inspector-tabs button:focus-visible, .drawing-square:focus-visible {
  outline: 2px solid var(--workspace-accent); outline-offset: -2px;
}

.inspector-body {
  min-height: 0;
  overflow: auto;
  padding: 12px;
  scrollbar-width: thin;
}

.context-feature-action { margin-bottom: 8px; }
.context-feature-action .el-icon { margin-left: 5px; }
.point-selection { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; color: var(--workspace-muted); }
.mode-toggle-btn {
  padding: 5px 10px;
  border: 1px solid var(--workspace-border);
  border-radius: var(--workspace-radius, 6px);
  color: #1d2c3e;
  background: var(--workspace-panel);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.mode-toggle-btn:hover:enabled { border-color: var(--workspace-accent); color: var(--workspace-accent); background: var(--workspace-hover, #f0f4fa); }
.mode-toggle-btn[aria-pressed='true'] { color: var(--workspace-accent); background: var(--workspace-active); border-color: var(--workspace-accent); }
.mode-toggle-btn:disabled { color: var(--el-text-color-disabled); background: var(--el-fill-color-lighter); cursor: default; }
.mode-toggle-btn:focus-visible { outline: 2px solid var(--workspace-accent); }
.inspector-elements h3 { margin: 0 0 8px; font-size: 12px; }
.selected-object { padding-bottom: 8px; margin-bottom: 12px; border-bottom: 1px solid var(--workspace-border); }
:deep(.panel-fold) {
  margin-block: 10px;
  padding: 7px 8px;
  border: 1px solid var(--workspace-border);
  border-radius: 4px;
}
:deep(.panel-fold > summary) {
  color: var(--el-text-color-regular);
  font-size: 12px;
  cursor: pointer;
}
:deep(.panel-fold[open] > summary) { margin-bottom: 8px; }
.object-list button { display: block; width: 100%; margin-top: 4px; }

.drawing-tools {
  display: grid;
  grid-template-columns: var(--workspace-tool-size);
  justify-content: center;
  gap: 5px;
}

.drawing-square {
  display: grid;
  place-items: center;
  width: var(--workspace-tool-size);
  height: var(--workspace-tool-size);
  background: var(--workspace-panel);
  color: inherit;
  border: 1px solid var(--workspace-border);
  border-radius: 4px;
  cursor: pointer;
  font-size: var(--workspace-icon-size);
}

.drawing-square:hover:enabled { border-color: var(--workspace-accent); }
.drawing-square[aria-pressed='true'] {
  background: var(--workspace-active);
  color: var(--workspace-accent);
  border-color: var(--workspace-accent);
}
.drawing-square:disabled { color: var(--el-text-color-disabled); background: var(--el-fill-color-lighter); cursor: default; }
.line-save-error { display: grid; gap: 6px; padding: 8px 10px; background: var(--workspace-panel);
  border: 1px solid var(--workspace-border); border-radius: 6px; font-size: 12px; color: #a6312d; }
.workspace-help { display: grid; gap: 8px; padding-left: 20px; }
.snap-settings { display: grid; gap: 10px; }
.snap-settings label { display: flex; align-items: center; gap: 8px; }


.hint {
  color: #909399;
  font-size: 12px;
  padding: 8px 0;
}

.init-error {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  background: rgba(245, 108, 108, 0.9);
  color: #fff;
  padding: 12px 20px;
  border-radius: 6px;
  font-size: 13px;
  text-align: center;
  z-index: 10;
  max-width: 400px;
}

.validation-toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}


.validation-toolbar .el-button {
  flex: 1;
}

.val-section {
  margin-bottom: 16px;
}

.val-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 500;
  color: inherit;
  margin-bottom: 8px;
}

.issue-list {
  max-height: 200px;
  overflow-y: auto;
}

.issue-item {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 4px 0;
  border-bottom: 1px solid var(--workspace-border);
  border-top: 0;
  border-right: 0;
  border-left: 0;
  background: transparent;
  text-align: left;
  font-family: inherit;
  font-size: 12px;
}

.issue-item.clickable {
  cursor: pointer;
}

.issue-item.clickable:hover {
  background: var(--el-color-primary-light-9);
}

.issue-msg {
  flex: 1;
  color: inherit;
  word-break: break-all;
  line-height: 1.5;
}

.issue-id {
  color: #909399;
  font-size: 11px;
  flex-shrink: 0;
}

.val-empty {
  font-size: 12px;
  color: #909399;
  padding: 8px 0;
}

.status-panel {
  border-top: 1px solid var(--workspace-border);
  padding-top: 10px;
  font-size: 12px;
}

.status-row {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  line-height: 24px;
  overflow-wrap: anywhere;
}

.status-row span:first-child {
  flex-shrink: 0;
  color: var(--workspace-muted);
}

@media (max-width: 740px) {
  .map-container {
    grid-template-columns: 46px minmax(0, 1fr);
    grid-template-rows: auto minmax(280px, 1fr) auto;
    grid-template-areas:
      'toolbar toolbar'
      'sidebar viewport'
      'inspector inspector';
    overflow: auto;
  }
  .detail-panel { max-height: 65vh; border-top: 1px solid var(--workspace-border); border-left: 0; }
}
</style>
