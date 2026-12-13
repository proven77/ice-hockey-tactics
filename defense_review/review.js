const byId = id => document.getElementById(id);
const board = byId("board");
const defender = byId("defender");
const shot = byId("shot");
const markers = byId("markers");

async function post(path, payload, signal) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    const failure = await response.json();
    const error = new Error(failure.error);
    error.status = response.status;
    error.invalidPlacement = failure.invalid_placement === true;
    throw error;
  }
  return response;
}

async function loadImage(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("無法讀取原始影像");
  return createImageBitmap(await response.blob());
}

function status(message, error = false) {
  byId("status").textContent = message;
  byId("status").dataset.error = error;
}

function drawLane(canvas, defense, project, coverage, scale = 1) {
  if (defense?.status !== "ready") return;
  const ctx = canvas.getContext("2d");
  const puck = project(defense.puck_m);
  const posts = defense.goal_posts_m.map(project);
  if (!puck || posts.some(point => !point)) return;

  function wedge([a, b], fill, outline) {
    ctx.beginPath();
    ctx.moveTo(...puck);
    ctx.lineTo(...a);
    ctx.lineTo(...b);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = outline;
    ctx.lineWidth = 2 * scale;
    ctx.stroke();
  }

  wedge(posts, "rgba(67, 184, 202, .16)", "#3daaba");
  for (const endpoints of coverage?.blocked_goal_spans_m ?? []) {
    const span = endpoints.map(project);
    if (span.every(Boolean)) wedge(span, "rgba(240, 161, 47, .42)", "#ce8624");
  }
  for (const [i, point] of [puck, ...posts].entries()) {
    ctx.beginPath();
    ctx.arc(...point, 4 * scale, 0, Math.PI * 2);
    ctx.fillStyle = i === 0 ? "#172025" : "#5de0ea";
    ctx.fill();
    ctx.lineWidth = scale;
    ctx.strokeStyle = "#fff";
    ctx.stroke();
  }
}

function draw(canvas, bitmap, foot, defense, project, coverage) {
  const ctx = canvas.getContext("2d");
  ctx.drawImage(bitmap, 0, 0);
  drawLane(canvas, defense, project, coverage, 2);
  if (!foot) return;

  const [x, y] = foot;
  ctx.beginPath();
  ctx.ellipse(x, y + 5, 30, 13, 0, 0, Math.PI * 2);
  ctx.lineWidth = 9;
  ctx.strokeStyle = "#162328";
  ctx.stroke();
  ctx.lineWidth = 4;
  ctx.strokeStyle = "#ffcf75";
  ctx.stroke();

  const tagX = x + 115 < canvas.width ? x + 39 : x - 114;
  const tagY = Math.max(0, Math.min(canvas.height - 48, y - 20));
  ctx.fillStyle = "#162328";
  ctx.fillRect(tagX, tagY, 75, 48);
  ctx.fillStyle = "#ffcf75";
  ctx.fillRect(tagX, tagY, 5, 48);
  ctx.font = "bold 36px system-ui";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("D1", tagX + 40, tagY + 25);
}

function download(name, blob) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

async function run() {
  const [data, original, reference] = await Promise.all([
    fetch("/case").then(response => response.json()),
    loadImage("/original.png"),
    loadImage("/reference.png"),
  ]);
  [shot.width, shot.height] = data.image_size;
  byId("reference").textContent = `第 ${data.reference_frame} 幀`;
  byId("keyframe").textContent = `第 ${data.frame} 幀`;

  const state = {
    reference: false, selected: false, ready: false, preparing: null,
    revision: 0, target: data.source_m, drag: null, result: null, showResult: false,
    measurement: null, measurementError: "",
    pose: null, view: "original", contactMode: false, job: null, redrawBusy: false,
    archive: null, archiveLoading: false, savingReview: false,
    contactDraft: null,
    reviewError: false,
  };
  const lane = byId("shot-lane");
  const suggest = byId("suggest");
  const saveAnimation = byId("save-animation");
  const { defense } = data;
  let applied = null;
  let animationRequest = null;
  let measuring = false;
  let queuedMeasurement = null;
  let contactSequence = 0;
  let contactRequest = Promise.resolve();
  let catalogSequence = 0;
  const redrawStatus = (message) => { byId("redraw-status").textContent = message; };

  function activeResult() {
    if (state.view === "pose") return state.pose;
    if (state.view === "preview") return state.result;
    if (!state.result) return null;
    return { bitmap: original, blob: null, report: { ...state.result.report,
      result_kind: "original", target_m: data.source_m, requested_target_m: state.target,
      applied_foot_px: data.source_px, expected_contact_px: data.source_px,
      position_review: {status: "original_frame"}, defense, animation: null } };
  }

  function contactLabel(review) {
    const measurement = review?.contact_measurement;
    const label = review?.reviewer?.startsWith("assistant") ? "assistant 接點估計，尚未使用者驗收"
      : review?.status === "usable_for_position_demo" ? "接點估計符合門檻，整體品質另行驗收" : "位置待確認";
    return measurement ? `${label} · ${measurement.error_px.toFixed(2)} px / ${measurement.error_m.toFixed(3)} m · 標點估計 ±${measurement.annotation_uncertainty_px} px`
      : `${label} · 點選承重冰刀與冰面接點，並核對人物合理性；看不清時保留待確認。`;
  }

  function drawContact() {
    const canvas = byId("contact-zoom");
    if (!state.pose || state.view !== "pose") return;
    const ctx = canvas.getContext("2d");
    const [x, y] = state.pose.report.expected_contact_px;
    const origin = [Math.max(0, Math.min(shot.width - 160, x - 80)), Math.max(0, Math.min(shot.height - 80, y - 40))];
    canvas.dataset.origin = JSON.stringify(origin);
    canvas.dataset.active = state.contactMode;
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(state.pose.bitmap, ...origin, 160, 80, 0, 0, 480, 240);
    for (const [point, color] of [[byId("show-target").checked ? state.pose.report.expected_contact_px : null, "#ffcf75"],
      [state.archive ? state.contactDraft : state.pose.report.position_review?.contact_measurement?.frame_px, "#53f0d5"]]) {
      if (!point) continue;
      const [u, v] = point.map((c, i) => (c - origin[i]) * 3);
      ctx.strokeStyle = color; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(u - 7, v); ctx.lineTo(u + 7, v); ctx.moveTo(u, v - 7); ctx.lineTo(u, v + 7); ctx.stroke();
    }
  }

  function fillHumanForm(snapshot) {
    const review = snapshot.report.human_review;
    byId("plausible").checked = review.person_and_contact_plausible;
    byId("repair-quality").value = review.source_repair_quality;
    byId("human-reviewer").value = review.reviewer;
    byId("human-notes").value = review.notes;
    byId("human-confirmed").checked = false;
    for (const input of byId("failure-reasons").querySelectorAll("input")) input.checked = review.failure_reasons.includes(input.value);
  }

  function drawRepair() {
    if (!state.archive || !state.pose) return;
    const [x, y, right, bottom] = state.archive.repair_rect;
    const width = right - x, height = bottom - y;
    const canvas = byId("repair-zoom"), ctx = canvas.getContext("2d");
    ctx.fillStyle = "#101619"; ctx.fillRect(0, 0, canvas.width, canvas.height);
    const scale = Math.min(310 / width, 270 / height);
    for (const [i, bitmap] of [original, state.pose.bitmap].entries()) {
      ctx.drawImage(bitmap, x, y, width, height, i * 320 + (320 - width * scale) / 2, 25, width * scale, height * scale);
      ctx.font = "14px system-ui"; ctx.textAlign = "left"; ctx.fillStyle = "#edf2f1";
      ctx.fillText(i ? "目前成圖" : "來源原圖", i * 320 + 8, 18);
    }
  }

  function renderHumanStatus() {
    const snapshot = state.archive;
    const visible = !!snapshot && !state.reference && state.view === "pose";
    byId("human-panel").hidden = !visible;
    if (!visible) return;
    const review = state.pose.report.human_review;
    const decisions = {pending: "待人工驗收", accept: "採用", reject: "不採用", unclear: "待複核"};
    byId("engineering-status").textContent = "自動檢查：保護區、目標區外與總編輯區外變更均為 0 px";
    byId("estimate-status").textContent = snapshot.report.historical_position_review?.reviewer?.startsWith("assistant")
      ? "歷史接點估計來源：assistant，與使用者驗收分開記錄。" : "既有生成報告：未包含使用者品質驗收。";
    byId("human-status").textContent = state.reviewError ? "人工紀錄未同步，請處理下方儲存訊息"
      : snapshot.review_test_mode
      ? `自動化測試紀錄：${decisions[review.decision]}，不列入使用者驗收`
      : `使用者驗收：${decisions[review.decision]}${review.updated_at ? ` · ${review.reviewer} · ${new Date(review.updated_at).toLocaleString()}` : ""}`;
    const canAccept = review.contact_measurement?.status === "estimated_within_threshold" && byId("plausible").checked
      && byId("repair-quality").value === "pass" && byId("human-confirmed").checked
      && !byId("failure-reasons").querySelector("input:checked");
    byId("human-accept").disabled = state.savingReview || state.reviewError || !canAccept;
    for (const id of ["human-reject", "human-unclear"]) byId(id).disabled = state.savingReview || state.reviewError;
    drawRepair();
  }

  async function refreshArchives() {
    const sequence = ++catalogSequence;
    try {
      const response = await fetch("/archive");
      if (!response.ok) throw new Error("無法讀取既有結果清單");
      const catalog = await response.json();
      if (sequence !== catalogSequence) return;
      const select = byId("archive-select"), selected = select.value;
      select.replaceChildren(new Option("選擇既有成圖", ""));
      for (const entry of catalog.results) {
        const decision = entry.user_accepted ? "使用者採用" : entry.human_review?.decision === "reject" ? "不採用"
          : entry.human_review?.decision === "unclear" ? "待複核" : "待人工驗收";
        const text = entry.available ? `${entry.label} · (${entry.target_m.map(v => v.toFixed(2)).join(", ")}) m · seed ${entry.seed} · ${decision}`
          : `${entry.label} · 無法載入：${entry.error}`;
        const option = new Option(text, entry.id);
        option.disabled = !entry.available;
        select.add(option);
      }
      select.value = selected;
      byId("archive-load").disabled = !select.value;
      byId("archive-summary").textContent = `${catalog.review_test_mode ? "自動化測試環境 · " : ""}第 ${data.frame} 幀 · ${catalog.results.filter(e => e.available).length} 張可核對 · 使用者採用 ${catalog.user_accepted_count} 張`;
    } catch (error) { byId("archive-error").textContent = error.message; }
  }

  async function loadArchive(id) {
    if (!id) return;
    const revision = invalidate();
    state.reference = false; state.selected = true; state.archiveLoading = true;
    byId("archive-error").textContent = "";
    update(); status("載入既有成圖與原始輸入中");
    try {
      const response = await fetch(`/archive/result?id=${encodeURIComponent(id)}`);
      if (!response.ok) throw new Error((await response.json()).error);
      const snapshot = await response.json();
      if (revision !== state.revision) return;
      const query = `id=${encodeURIComponent(id)}&binding=${snapshot.binding_hash}`;
      const images = await Promise.allSettled(["image", "preview"].map(async kind => {
        const response = await fetch(`/archive/${kind}?${query}`);
        if (!response.ok) throw new Error((await response.json()).error);
        const blob = await response.blob();
        return {blob, bitmap: await createImageBitmap(blob)};
      }));
      if (images.some(result => result.status === "rejected") || revision !== state.revision) {
        for (const result of images) if (result.status === "fulfilled") result.value.bitmap.close();
        const failure = images.find(result => result.status === "rejected");
        if (failure) throw failure.reason;
        return;
      }
      applied?.bitmap.close();
      applied = {...images[1].value, report: snapshot.preview_report};
      state.result = applied;
      state.pose = {...images[0].value, report: snapshot.report};
      state.target = [...snapshot.report.target_m]; state.archive = snapshot;
      state.contactDraft = snapshot.report.human_review.contact_measurement?.frame_px ?? null;
      const fallback = snapshot.report.contact_comparison?.prefer_preview;
      state.view = fallback ? "preview" : "pose"; state.showResult = true;
      markers.checked = false; byId("show-target").checked = false;
      fillHumanForm(snapshot);
      status(fallback ? "此成圖需複核，已顯示預覽。按「姿態重繪」可查閱與重新核對。" : "既有成圖已載入，先檢查乾淨圖，再標記承重冰刀接點");
      redrawStatus(`歷史結果 · seed ${snapshot.report.seed} · ${snapshot.report.image_sha256.slice(0, 12)}`);
      byId("human-save-status").textContent = "接點與草稿會儲存；採用需按下明確的驗收決定。";
      update();
      shot.scrollIntoView({block: "start", behavior: "instant"});
    } catch (error) {
      if (revision === state.revision) { byId("archive-error").textContent = error.message; status(error.message, true); }
    } finally {
      if (revision === state.revision) { state.archiveLoading = false; update(); }
    }
  }

  async function saveHuman(decision, point = state.contactDraft) {
    const archive = state.archive, pose = state.pose, revision = state.revision;
    if (!archive || !pose) return;
    state.contactDraft = point;
    const sequence = ++contactSequence;
    const payload = {id: archive.entry.id, binding_hash: archive.binding_hash, decision, point,
      plausible: byId("plausible").checked, repair_quality: byId("repair-quality").value,
      failure_reasons: [...byId("failure-reasons").querySelectorAll("input:checked")].map(input => input.value),
      reviewer: byId("human-reviewer").value, notes: byId("human-notes").value,
      confirmed: byId("human-confirmed").checked};
    if (decision === "pending") byId("human-confirmed").checked = false;
    state.savingReview = true; state.reviewError = false;
    byId("human-save-status").textContent = "儲存人工紀錄中…"; update();
    const task = contactRequest.catch(() => {}).then(async () => {
      if (revision !== state.revision || state.pose !== pose) return;
      payload.revision = state.archive.report.human_review.revision;
      const response = await post("/archive/review", payload);
      const snapshot = await response.json();
      if (revision !== state.revision || state.pose !== pose) return;
      state.archive = snapshot; pose.report = snapshot.report;
      if (sequence === contactSequence) byId("human-save-status").textContent = snapshot.review_test_mode
        ? "已儲存自動化測試資料，不計入人工品質驗收。" : "已儲存；修改接點或檢查項目會重新回到待驗收。";
    });
    contactRequest = task;
    try { await task; }
    catch (error) {
      if (revision === state.revision) {
        state.reviewError = true;
        byId("human-save-status").textContent = error.message + (error.status === 400
          ? " 儲存未完成，請檢查欄位後再試。" : " 儲存未完成，請重新載入這張成圖。");
      }
    }
    finally {
      if (revision === state.revision && sequence === contactSequence) {
        state.savingReview = false;
        if (!state.reviewError && decision === "reject" && state.view === "pose") {
          state.view = "preview"; state.contactMode = false;
          status("已儲存不採用，切回即時預覽。按「姿態重繪」可重新核對。");
        }
        update(); refreshArchives();
      }
    }
  }

  function locate(node, target) {
    node.style.left = `${100 * target[0] / data.rink_size[0]}%`;
    node.style.top = `${100 * target[1] / data.rink_size[1]}%`;
  }

  for (const track of data.tracks) {
    const dot = document.createElement("span");
    dot.className = `track team-${track.team}`;
    locate(dot, track.position);
    byId("tracks").append(dot);
  }

  function iceToPixel([x, y]) {
    const [u, v, w] = data.ice_to_image.map(row => row[0] * x + row[1] * y + row[2]);
    const point = [u / w, v / w];
    return point.every((coordinate, index) => coordinate >= 0 && coordinate < data.image_size[index])
      ? point : null;
  }

  function updateDefense(measurement) {
    lane.getContext("2d").clearRect(0, 0, lane.width, lane.height);
    const summary = byId("coverage");
    const detail = byId("coverage-detail");
    suggest.hidden = true;
    if (state.reference || defense.status !== "ready") {
      summary.textContent = state.reference ? "前一幀僅供畫面對照" : defense.reason;
      detail.textContent = "";
      return;
    }
    drawLane(lane, defense,
      ([x, y]) => [x * lane.width / data.rink_size[0], y * lane.height / data.rink_size[1]],
      measurement?.after);
    const before = defense.before.blocked_pct.toFixed(1);
    const after = measurement?.after;
    if (after) {
      const change = measurement.delta_percentage_points;
      const signedChange = (change > 0 ? "+" : "") + change.toFixed(1);
      const central = after.central_blocked ? "已封住" : "仍開放";
      summary.textContent = `原位 ${before}% → 落點 ${after.blocked_pct.toFixed(1)}%（${signedChange} 個百分點）`;
      detail.textContent = `遮擋 ${after.blocked_angle_deg.toFixed(1)}° / ${defense.opening_angle_deg.toFixed(1)}° · 中央射門線${central} · D1 半徑 ${defense.blocking_radius_m.toFixed(2)} m`;
    } else {
      summary.textContent = state.measurementError || `原位 ${before}% · 量測落點中`;
      detail.textContent = "";
    }
    const suggestion = defense.suggestion;
    if (suggestion.status === "available") {
      suggest.hidden = false;
      suggest.textContent = `套用規則站位（${suggestion.distance_m.toFixed(2)} m）`;
    } else {
      const note = suggestion.status === "keep" ? "原位已封住中央方向，建議保留。" : suggestion.reason;
      detail.textContent = [detail.textContent, note].filter(Boolean).join(" · ");
    }
  }

  async function measurePreview() {
    if (measuring || !queuedMeasurement) return;
    measuring = true;
    const { target, revision } = queuedMeasurement;
    queuedMeasurement = null;
    try {
      const response = await post("/measure", { target });
      const measurement = await response.json();
      if (revision === state.revision && target === state.target && !state.result) {
        state.measurement = measurement;
        update();
      }
    } catch (error) {
      if (revision === state.revision && target === state.target && !state.result) {
        state.measurementError = error.message;
        update();
      }
    } finally {
      measuring = false;
      measurePreview();
    }
  }

  function previewTarget() {
    state.measurement = null;
    state.measurementError = "";
    if (defense.status === "ready" && state.target !== data.source_m) {
      queuedMeasurement = { target: state.target, revision: state.revision };
      measurePreview();
    }
    update();
  }

  function update() {
    const { result, target, selected, reference: preview } = state;
    const active = activeResult();
    const show = !preview && state.view !== "original" && !!active;
    let foot = null;
    if (markers.checked && !preview && selected) {
      foot = show ? active.report.applied_foot_px : result ? data.source_px : iceToPixel(target);
    }
    const measurement = result?.report.defense ?? state.measurement ?? (target === data.source_m ? defense : null);
    const overlay = markers.checked && !preview ? defense : null;
    draw(shot, preview ? reference : show ? active.bitmap : original, foot, overlay, iceToPixel,
      show || !result ? measurement?.after : defense.before);
    updateDefense(measurement);
    const note = byId("comparison"), comparison = state.pose?.report.contact_comparison;
    note.hidden = !comparison || preview || state.view === "original";
    if (!note.hidden) {
      const risk = comparison.central_changed ? "中央封線判斷不同" : comparison.central_sensitive ? "中央判斷對標點敏感" : "";
      const detail = comparison.marked_pct == null ? "無射門量測" :
        `指定 ${comparison.planned_pct.toFixed(1)}% · 成圖標點 ${comparison.marked_pct.toFixed(1)}%（${comparison.difference_pp.toFixed(1)} 個百分點） · ±2 px 取樣 ${comparison.sample_range_pct.map(n=>n.toFixed(1)).join("–")}%`;
      note.textContent = state.savingReview || state.reviewError ? "標點尚未同步" :
        [comparison.prefer_preview ? "建議使用預覽" : "", risk, comparison.status === "unmarked" ? "成圖未標點" : detail,
          "戰術板與動畫沿用指定位置"].filter(Boolean).join(" · ");
    }
    byId("shot-title").textContent = show ? state.view === "pose" ? "姿態重繪 · D1" : "即時合成預覽" : "原鏡頭";
    byId("original").setAttribute("aria-pressed", state.view === "original");
    byId("result").setAttribute("aria-pressed", state.view === "preview");
    byId("pose-result").setAttribute("aria-pressed", state.view === "pose");
    byId("result").disabled = preview || !result;
    byId("pose-result").disabled = preview || !state.pose;
    byId("redraw").disabled = preview || !result || !data.redraw?.supported || state.redrawBusy || !!state.archive || state.archiveLoading;
    byId("redraw").title = state.archive ? "目前核對既有成圖；拖曳新位置後可重繪" : "產生目前落點的姿態圖";
    byId("redraw").textContent = state.redrawBusy ? "重繪處理中…" : "重繪 D1";
    byId("reviewed-target").hidden = preview || !data.redraw?.preset;
    byId("contact-panel").hidden = preview || state.view !== "pose" || !state.pose;
    byId("contact-mode").setAttribute("aria-pressed", state.contactMode);
    shot.dataset.contact = state.contactMode && state.view === "pose";
    if (state.pose) byId("contact-status").textContent = contactLabel(state.pose.report.position_review);
    drawContact();
    renderHumanStatus();
    for (const id of ["save-clean", "save-annotated", "save-report"]) byId(id).disabled = preview || !result || state.savingReview || state.reviewError;
    saveAnimation.disabled = preview || !result || state.view === "original" || animationRequest !== null;
    saveAnimation.textContent = animationRequest ? "動畫匯出中…" : "戰術動畫 MP4";
    byId("reference").setAttribute("aria-pressed", preview);
    byId("keyframe").setAttribute("aria-pressed", !preview);
    defender.hidden = preview;
    byId("tracks").hidden = preview;
    defender.disabled = preview;
    defender.setAttribute("aria-pressed", selected);
    byId("reset").disabled = preview || !selected;
    locate(defender, target);
    const distance = Math.hypot(target[0] - data.source_m[0], target[1] - data.source_m[1]);
    byId("position").textContent = preview ? "前一幀 · 影片參考"
      : `D1　(${target[0].toFixed(2)}, ${target[1].toFixed(2)}) m　·　位移 ${distance.toFixed(2)} m`;
  }

  function invalidate() {
    state.revision += 1;
    animationRequest?.abort();
    animationRequest = null;
    state.result = null;
    state.showResult = false;
    if (state.job) post("/redraw/cancel", { id: state.job }).catch(() => {});
    state.job = null;
    state.redrawBusy = false;
    state.pose?.bitmap.close();
    state.pose = null;
    state.contactMode = false;
    state.archive = null; state.archiveLoading = false; state.savingReview = false;
    state.contactDraft = null;
    state.reviewError = false;
    contactSequence += 1;
    byId("plausible").checked = false;
    state.view = "original";
    redrawStatus("落點已更新；套用預覽後可重繪。");
    state.measurement = null;
    state.measurementError = "";
    queuedMeasurement = null;
    return state.revision;
  }

  function restorePosition() {
    state.target = applied?.report.target_m ?? data.source_m;
    state.result = applied;
    state.showResult = !!applied;
    state.view = applied ? "preview" : "original";
    state.measurement = null;
    state.measurementError = "";
    update();
  }

  function prepare(retry = false) {
    if (state.ready) return Promise.resolve();
    if (state.preparing) return state.preparing;
    state.preparing = (async () => {
      let response = await post("/prepare", { retry });
      while (response.status === 202) {
        await new Promise(resolve => setTimeout(resolve, 500));
        response = await post("/prepare", {});
      }
      state.ready = true;
    })().finally(() => { state.preparing = null; });
    return state.preparing;
  }

  function showError(error) {
    status(error.message, true);
    byId("retry").hidden = state.ready;
  }

  async function select(retry = false) {
    const wasSelected = state.selected;
    state.selected = true;
    byId("retry").hidden = true;
    update();
    if (state.ready) {
      if (!wasSelected) status("已選取 D1，可以拖曳球員");
      return;
    }
    const revision = state.revision;
    status("修補中，可以先拖曳 D1");
    try {
      await prepare(retry);
      if (revision === state.revision) status("修補背景已就緒");
    } catch (error) {
      if (revision === state.revision) showError(error);
    }
  }

  async function apply(endedAt, retry = false) {
    const measurement = state.measurement;
    const revision = invalidate();
    const target = state.target;
    const warm = state.ready;
    if (measurement?.target_m?.every((value, i) => value === target[i])) {
      state.measurement = measurement;
      update();
    } else {
      previewTarget();
    }
    byId("retry").hidden = true;
    status(warm ? "合成中" : "修補中，已保留目前落點");
    try {
      await prepare(retry);
      if (revision !== state.revision) return;
      const response = await post("/render", { target });
      const report = JSON.parse(response.headers.get("X-Placement"));
      const blob = await response.blob();
      const bitmap = await createImageBitmap(blob);
      if (revision !== state.revision) {
        bitmap.close();
        return;
      }
      applied?.bitmap.close();
      applied = { report, blob, bitmap };
      state.result = applied;
      state.showResult = true;
      state.view = "preview";
      update();
      status(report.clipped_player_pixels ? "What-If 已就緒，已保留原畫面的遮擋物。" : "What-If 已就緒");
      if (warm) {
        requestAnimationFrame(() => requestAnimationFrame(() => {
          if (revision === state.revision) performance.measure("what-if-preview", { start: endedAt, end: performance.now() });
        }));
      }
    } catch (error) {
      if (revision !== state.revision) return;
      if (error.invalidPlacement) {
        invalidate();
        restorePosition();
        status(error.message + " 已回到上一個有效站位。", true);
      } else {
        showError(error);
      }
    }
  }

  async function redraw() {
    if (!state.result || state.redrawBusy) return;
    const revision = state.revision;
    const target = [...state.target];
    const started = performance.now();
    state.redrawBusy = true;
    update();
    redrawStatus("檢查目前落點快取與輸入…");
    try {
      let job = await (await post("/redraw", { target })).json();
      const readyOnSubmit = job.state === "ready";
      if (revision !== state.revision) {
        post("/redraw/cancel", {id: job.id}).catch(() => {});
        return;
      }
      state.job = job.id;
      while (job.state === "queued" || job.state === "running") {
        redrawStatus(job.state === "queued" ? "已排隊；可以繼續拖曳或切換畫面。" : "建立姿態／重繪中；可以繼續拖曳。首次載入模型可能較久。");
        await new Promise(resolve => setTimeout(resolve, 250));
        if (revision !== state.revision || state.job !== job.id) return;
        const response = await fetch(`/redraw/status?id=${encodeURIComponent(job.id)}`);
        if (!response.ok) throw new Error("無法取得重繪狀態，可重試。");
        job = await response.json();
      }
      if (revision !== state.revision || state.job !== job.id) return;
      if (job.state !== "ready") throw new Error(job.error || "工作已被新要求取代，可重試。");
      if (job.report.source_frame !== data.frame || !job.target_m.every((v, i) => v === state.target[i])) throw new Error("重繪來源或落點不符，已拒絕套用。");
      const response = await fetch(`/redraw/image?id=${encodeURIComponent(job.id)}`);
      if (!response.ok) throw new Error("無法讀取重繪結果");
      const blob = await response.blob();
      const bitmap = await createImageBitmap(blob);
      if (revision !== state.revision || state.job !== job.id) { bitmap.close(); return; }
      state.pose?.bitmap.close();
      state.pose = { blob, bitmap, report: {...job.report,
        delivery: readyOnSubmit ? "memory_cache" : job.report.provenance === "new_generation" ? "generated_or_joined_job" : "disk_cache"} };
      state.view = job.report.contact_comparison?.prefer_preview ? "preview" : "pose";
      state.contactMode = false;
      byId("plausible").checked = job.report.position_review?.person_and_contact_plausible === true;
      state.pose.report.ui_result_ready_seconds = (performance.now() - started) / 1000;
      update();
      const outcome = state.pose.report.delivery.includes("cache") ? "快取已載入" : "重繪完成";
      redrawStatus(`${outcome} · seed ${job.report.seed} · ${contactLabel(job.report.position_review)}`);
      // Painting can pause in a background tab; completion must not depend on a repaint callback.
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (revision !== state.revision || state.job !== job.id) return;
        const elapsed = (performance.now() - started) / 1000;
        state.pose.report.ui_display_seconds = elapsed;
        performance.measure("pose-redraw-display", {start: started, end: performance.now()});
        redrawStatus(`${outcome} · seed ${job.report.seed} · 顯圖 ${elapsed.toFixed(2)} s · 本頁排隊 ${job.report.queue_seconds.toFixed(2)} s · ${contactLabel(job.report.position_review)}`);
      }));
    } catch (error) {
      if (revision === state.revision) redrawStatus(error.message + " 即時預覽仍可使用，按重繪 D1 重試。");
    } finally {
      if (revision === state.revision) { state.redrawBusy = false; update(); }
    }
  }

  async function saveContact(point) {
    if (state.archive) return saveHuman("pending", point);
    const pose = state.pose;
    const revision = state.revision;
    if (!pose || state.view !== "pose") return;
    const sequence = ++contactSequence;
    const plausible = point !== null && byId("plausible").checked;
    state.savingReview = true; state.reviewError = false; update();
    try {
      const request = contactRequest.catch(() => {}).then(() => post("/redraw/contact", {
        id: pose.report.job_id, point, plausible }));
      contactRequest = request;
      const response = await request;
      const job = await response.json();
      if (revision !== state.revision || state.pose !== pose || sequence !== contactSequence) return;
      state.pose.report.position_review = job.report.position_review;
      state.pose.report.contact_comparison = job.report.contact_comparison;
      update();
    } catch (error) {
      if (revision === state.revision && state.pose === pose && sequence === contactSequence) {
        state.reviewError = true; redrawStatus(error.message);
      }
    } finally {
      if (revision === state.revision && state.pose === pose && sequence === contactSequence) {
        state.savingReview = false; update();
      }
    }
  }

  function switchFrame(preview) {
    invalidate();
    applied?.bitmap.close();
    applied = null;
    state.reference = preview;
    state.selected = false;
    state.target = data.source_m;
    state.drag = null;
    byId("retry").hidden = true;
    status(preview ? "前一幀供對照。回到關鍵幀可編輯。" : "選取 D1 開始復盤");
    update();
  }

  function constrainToIce(target, rect) {
    const markerRadius = defender.offsetWidth / 2 + 4;
    const padding = markerRadius * Math.max(data.rink_size[0] / rect.width, data.rink_size[1] / rect.height);
    const radius = data.rink_corner_radius_m;
    const inset = Math.max(radius, padding);
    const center = target.map((value, i) => {
      const lower = Math.min(inset, data.rink_size[i] / 2);
      return Math.max(lower, Math.min(data.rink_size[i] - lower, value));
    });
    const difference = target.map((value, i) => value - center[i]);
    const distance = Math.hypot(...difference);
    const limit = Math.max(0, radius - padding);
    if (distance <= limit) return target;
    return center.map((value, i) => value + difference[i] * limit / distance);
  }

  function pointerPosition(event, rect, offset) {
    const position = [event.clientX - rect.left, event.clientY - rect.top];
    const target = position.map((value, i) => (value - offset[i]) * data.rink_size[i] / [rect.width, rect.height][i]);
    return constrainToIce(target, rect);
  }

  defender.addEventListener("pointerdown", event => {
    if (event.button !== 0 || state.drag) return;
    event.preventDefault();
    defender.focus();
    const rect = board.getBoundingClientRect();
    const offset = [event.clientX - rect.left - state.target[0] / data.rink_size[0] * rect.width,
                    event.clientY - rect.top - state.target[1] / data.rink_size[1] * rect.height];
    state.drag = { id: event.pointerId, x: event.clientX, y: event.clientY, rect, offset, moved: false };
    defender.setPointerCapture(event.pointerId);
    select();
  });

  defender.addEventListener("pointermove", event => {
    const drag = state.drag;
    if (!drag || event.pointerId !== drag.id) return;
    if (!drag.moved) {
      if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 3) return;
      drag.moved = true;
      invalidate();
    }
    state.target = pointerPosition(event, drag.rect, drag.offset);
    previewTarget();
  });

  defender.addEventListener("pointerup", event => {
    const drag = state.drag;
    if (!drag || event.pointerId !== drag.id) return;
    state.drag = null;
    if (drag.moved) {
      state.target = pointerPosition(event, drag.rect, drag.offset);
      apply(event.timeStamp);
    }
  });

  function cancelDrag() {
    if (!state.drag) return;
    state.drag = null;
    invalidate();
    restorePosition();
    status("已取消拖曳");
  }

  defender.addEventListener("pointercancel", cancelDrag);
  defender.addEventListener("lostpointercapture", cancelDrag);
  defender.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (state.target === data.source_m) select();
      else apply(event.timeStamp);
      return;
    }
    const delta = { ArrowLeft: [-.2, 0], ArrowRight: [.2, 0], ArrowUp: [0, -.2], ArrowDown: [0, .2] }[event.key];
    if (!delta || state.drag) return;
    event.preventDefault();
    const target = constrainToIce(state.target.map((value, i) => value + delta[i]), board.getBoundingClientRect());
    if (target.every((value, i) => value === state.target[i])) return;
    invalidate();
    state.target = target;
    select();
    previewTarget();
  });

  byId("reset").onclick = () => switchFrame(false);
  byId("reference").onclick = () => switchFrame(true);
  byId("keyframe").onclick = () => switchFrame(false);
  suggest.onclick = event => {
    state.selected = true;
    state.target = defense.suggestion.target_m;
    apply(event.timeStamp);
  };
  byId("reviewed-target").onclick = event => {
    state.selected = true; state.target = [...data.redraw.preset.target_m]; apply(event.timeStamp);
  };
  byId("redraw").onclick = redraw;
  byId("archive-select").onchange = () => { byId("archive-load").disabled = !byId("archive-select").value; };
  byId("archive-load").onclick = () => loadArchive(byId("archive-select").value);
  byId("show-target").onchange = update;
  for (const id of ["repair-quality", "human-reviewer", "human-notes"]) byId(id).onchange = () => saveHuman("pending");
  for (const input of byId("failure-reasons").querySelectorAll("input")) input.onchange = () => saveHuman("pending");
  byId("human-confirmed").onchange = update;
  for (const decision of ["accept", "reject", "unclear"]) byId("human-" + decision).onclick = () => saveHuman(decision);
  byId("original").onclick = () => { state.view = "original"; state.contactMode = false; update(); };
  byId("result").onclick = () => { state.view = "preview"; state.contactMode = false; update(); };
  byId("pose-result").onclick = () => { state.view = "pose"; update(); };
  byId("contact-mode").onclick = () => { state.contactMode = !state.contactMode; update(); };
  byId("contact-clear").onclick = () => { byId("plausible").checked = false; saveContact(null); };
  byId("plausible").onchange = () => state.archive ? saveHuman("pending") : saveContact(state.pose?.report.position_review?.contact_measurement?.frame_px ?? null);
  shot.onclick = event => {
    if (!state.contactMode || state.view !== "pose") return;
    const rect = shot.getBoundingClientRect();
    saveContact([(event.clientX - rect.x) * shot.width / rect.width, (event.clientY - rect.y) * shot.height / rect.height]);
  };
  byId("contact-zoom").onclick = event => {
    if (!state.contactMode || state.view !== "pose") return;
    const canvas = byId("contact-zoom");
    const rect = canvas.getBoundingClientRect();
    const origin = JSON.parse(canvas.dataset.origin);
    saveContact([origin[0] + (event.clientX - rect.x) * 160 / rect.width, origin[1] + (event.clientY - rect.y) * 80 / rect.height]);
  };
  byId("retry").onclick = () => {
    if (state.target === data.source_m) select(true);
    else apply(performance.now(), true);
  };
  markers.onchange = update;
  byId("save-clean").onclick = async () => {
    const result = activeResult();
    const revision = state.revision, view = state.view;
    if (!result) return;
    const blob = result.blob ?? await (await fetch("/original.png")).blob();
    if (revision === state.revision && view === state.view) download("what-if.png", blob);
  };
  byId("save-report").onclick = () => download("report.json",
    new Blob([JSON.stringify(activeResult().report, null, 2) + "\n"], { type: "application/json" }));
  saveAnimation.onclick = async () => {
    if (!state.result || state.reference || animationRequest) return;
    const target = state.result.report.target_m;
    const request = new AbortController();
    animationRequest = request;
    update();
    try {
      const response = await post("/animation", { target }, request.signal);
      const blob = await response.blob();
      if (animationRequest === request) {
        download("tactical-path.mp4", blob);
        status("戰術動畫已匯出");
      }
    } catch (error) {
      if (animationRequest === request) status("無法匯出戰術動畫。" + error.message, true);
    } finally {
      if (animationRequest === request) {
        animationRequest = null;
        update();
      }
    }
  };
  byId("save-annotated").onclick = () => {
    const canvas = document.createElement("canvas");
    [canvas.width, canvas.height] = data.image_size;
    const result = activeResult();
    const revision = state.revision, view = state.view;
    const measurement = result.report.defense;
    draw(canvas, result.bitmap, result.report.applied_foot_px, measurement, iceToPixel, measurement.after ?? measurement.before);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#162328";
    const kind = {original: "Original", opencv_preview: "Preview", pose_redraw: "Pose redraw"}[result.report.result_kind];
    const caption = measurement.status === "ready" && measurement.after
      ? `${kind}   ·   Planned ${measurement.before.blocked_pct.toFixed(1)}% → ${measurement.after.blocked_pct.toFixed(1)}%` +
        (result.report.contact_comparison?.marked_pct != null ? `   ·   Marked ${result.report.contact_comparison.marked_pct.toFixed(1)}%` : "")
      : kind;
    ctx.font = "bold 28px system-ui";
    ctx.fillRect(20, 20, ctx.measureText(caption).width + 30, 48);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillStyle = "#ffcf75";
    ctx.fillText(caption, 34, 53);
    canvas.toBlob(blob => {
      if (revision !== state.revision || view !== state.view) return;
      if (blob) download("what-if-annotated.png", blob);
      else status("無法匯出分析圖", true);
    }, "image/png");
  };
  switchFrame(false);
  if (data.anchor_version) {
    document.querySelector(".archive-bar").hidden = !data.archive_enabled;
    document.querySelector(".archive-bar h2").textContent = "5.5 冰刀中點實驗";
    byId("hint").textContent = "冰刀接地段中點 v2 實驗 · 舊圖仍保留在原復盤服務。";
  }
  if (!data.anchor_version || data.archive_enabled) refreshArchives();
}

run().catch(error => status(error.message, true));
