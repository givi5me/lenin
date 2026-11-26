(() => {
  "use strict";

  const ASCII_PUNCT_RE = /[!"#$%&'()*+,\-./:;<=>?@[\\\]^_`{|}~]/g;
  const WORD_RE = /[0-9a-zа-яё]+/gi;
  const NEMO_WORKER_URL = "https://lenin-embed.lenin-pssl.workers.dev/embed";
  const IDB_NAME = "lenin_pssl_idb_v2";
  const IDB_STORE = "blobs";

  // Глобальное состояние поискового движка
  const state = {
    ready: false,
    meta: null,          // { model, dim, total_chunks, main_chunks, vols, works, chunks }
    pieceMap: null,      // Map<string, [id, logProb]>
    maxPieceLen: 16,
    unkId: 1,
    dim: 128,
    tokScales: null,     // Float32Array(V)
    tokInt8: null,       // Int8Array(V * dim)
    chunkInt8: null,     // Int8Array(N * dim)
    nemoDim: 256,
    nemoInt8: null,      // Int8Array(N * 256) — векторы nvidia/nemotron-3.5-embed-1b
    nemoReadyPromise: null,
    nemoVecCache: new Map(), // normQuery -> Float32Array(256)
    chunkVol: null,      // Uint8Array(N)
    chunkNotes: null,    // Uint8Array(N)
    workLower: null,     // Array<string>
    lexIndex: null,      // Object<stem7, deltaArray>
    volCache: new Map(), // vol (1..55) -> Promise<Array<string>>
    selectedVolTab: 1,
    readerVol: 1,
    readerStartIdx: 0,
    readerFocusIdx: 0,
    lastQuery: "",
    searchSeq: 0,
    abortCtrl: null,
  };

  // DOM-элементы
  const el = {
    themeBtn: document.getElementById("themeBtn"),
    navTabs: document.querySelectorAll(".nav-tab"),
    tabSearch: document.getElementById("tab-search"),
    tabVolumes: document.getElementById("tab-volumes"),
    tabResearch: document.getElementById("tab-research"),
    loaderBox: document.getElementById("loaderBox"),
    loaderText: document.getElementById("loaderText"),
    loaderDetail: document.getElementById("loaderDetail"),
    progressTrack: document.getElementById("progressTrack"),
    progressFill: document.getElementById("progressFill"),
    searchForm: document.getElementById("searchForm"),
    queryInput: document.getElementById("queryInput"),
    clearQueryBtn: document.getElementById("clearQueryBtn"),
    searchSubmitBtn: document.getElementById("searchSubmitBtn"),
    modeSelect: document.getElementById("modeSelect"),
    volPresetSelect: document.getElementById("volPresetSelect"),
    volCustomInput: document.getElementById("volCustomInput"),
    limitSelect: document.getElementById("limitSelect"),
    withNotesCheck: document.getElementById("withNotesCheck"),
    resultsSummary: document.getElementById("resultsSummary"),
    resultsContainer: document.getElementById("resultsContainer"),
    volsSidebar: document.getElementById("volsSidebar"),
    volDetail: document.getElementById("volDetail"),
    readerBackdrop: document.getElementById("readerBackdrop"),
    readerMeta: document.getElementById("readerMeta"),
    readerTitle: document.getElementById("readerTitle"),
    readerBody: document.getElementById("readerBody"),
    readerPrevBtn: document.getElementById("readerPrevBtn"),
    readerNextBtn: document.getElementById("readerNextBtn"),
    readerRangeInfo: document.getElementById("readerRangeInfo"),
    closeReaderBtn: document.getElementById("closeReaderBtn"),
  };

  // ─────────────────────────── Тема оформления ───────────────────────────
  function initTheme() {
    const saved = localStorage.getItem("lenin_theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const theme = saved || (prefersDark ? "dark" : "light");
    applyTheme(theme);
    el.themeBtn.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      localStorage.setItem("lenin_theme", next);
      applyTheme(next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    el.themeBtn.textContent = theme === "dark" ? "Светлая тема" : "Тёмная тема";
  }

  // ─────────────────────────── Декодирование GZIP и Float16 ───────────────────────────
  function decodeFloat16(u16) {
    const sign = (u16 & 0x8000) ? -1 : 1;
    const exp = (u16 >> 10) & 0x1f;
    const frac = u16 & 0x03ff;
    if (exp === 0) {
      return frac === 0 ? 0 : sign * Math.pow(2, -14) * (frac / 1024);
    }
    if (exp === 31) {
      return frac === 0 ? sign * Infinity : NaN;
    }
    return sign * Math.pow(2, exp - 15) * (1 + frac / 1024);
  }

  async function fetchGzArrayBuffer(url, onBytes) {
    const resp = await fetch(url);
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status} при загрузке ${url}`);
    }
    let rawBuf;
    if (resp.body && onBytes) {
      const reader = resp.body.getReader();
      const chunks = [];
      let total = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value);
        total += value.byteLength;
        onBytes(total);
      }
      const merged = new Uint8Array(total);
      let offset = 0;
      for (const c of chunks) {
        merged.set(c, offset);
        offset += c.byteLength;
      }
      rawBuf = merged.buffer;
    } else {
      rawBuf = await resp.arrayBuffer();
      if (onBytes) onBytes(rawBuf.byteLength);
    }

    const head = new Uint8Array(rawBuf, 0, Math.min(2, rawBuf.byteLength));
    // Проверяем сигнатуру gzip (0x1f 0x8b) на случай, если сервер уже распаковал ответ
    if (head.length === 2 && head[0] === 0x1f && head[1] === 0x8b) {
      if (typeof DecompressionStream === "undefined") {
        throw new Error("Ваш браузер не поддерживает DecompressionStream('gzip'). Обновите браузер.");
      }
      const ds = new DecompressionStream("gzip");
      const decompressedStream = new Blob([rawBuf]).stream().pipeThrough(ds);
      return await new Response(decompressedStream).arrayBuffer();
    }
    return rawBuf;
  }

  async function fetchGzJson(url, onBytes) {
    const buf = await fetchGzArrayBuffer(url, onBytes);
    const text = new TextDecoder("utf-8").decode(buf);
    return JSON.parse(text);
  }

  // ─────────────────────────── Кэширование распакованного индекса в IndexedDB ───────────────────────────
  let idbPromise = null;
  function openIdb() {
    if (typeof indexedDB === "undefined") return Promise.resolve(null);
    if (!idbPromise) {
      idbPromise = new Promise((resolve) => {
        try {
          const req = indexedDB.open(IDB_NAME, 1);
          req.onupgradeneeded = () => {
            const db = req.result;
            if (!db.objectStoreNames.contains(IDB_STORE)) {
              db.createObjectStore(IDB_STORE);
            }
          };
          req.onsuccess = () => resolve(req.result);
          req.onerror = () => resolve(null);
        } catch {
          resolve(null);
        }
      });
    }
    return idbPromise;
  }

  async function idbGet(key) {
    const db = await openIdb();
    if (!db) return undefined;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(IDB_STORE, "readonly");
        const req = tx.objectStore(IDB_STORE).get(key);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(undefined);
      } catch {
        resolve(undefined);
      }
    });
  }

  async function idbSet(key, val) {
    const db = await openIdb();
    if (!db) return;
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).put(val, key);
    } catch {
      // игнорируем нехватку квоты
    }
  }

  async function cachedGzArrayBuffer(url, onBytes) {
    const hit = await idbGet(url);
    if (hit instanceof ArrayBuffer && hit.byteLength > 0) {
      if (onBytes) onBytes(Math.round(hit.byteLength * 0.45));
      return hit;
    }
    const buf = await fetchGzArrayBuffer(url, onBytes);
    idbSet(url, buf);
    return buf;
  }

  async function cachedGzJson(url, onBytes) {
    const hit = await idbGet(url);
    if (hit !== undefined && !(hit instanceof ArrayBuffer)) {
      if (onBytes) onBytes(400_000);
      return hit;
    }
    const obj = await fetchGzJson(url, onBytes);
    idbSet(url, obj);
    return obj;
  }

  // ─────────────────────────── Инициализация индекса ───────────────────────────
  async function loadNemoIndex() {
    try {
      const nemoBuf = await cachedGzArrayBuffer("data/nemo_emb.bin.gz");
      const dv = new DataView(nemoBuf);
      const nChunks = dv.getUint32(0, true);
      const dim = dv.getUint32(4, true);
      state.nemoDim = dim;
      state.nemoInt8 = new Int8Array(nemoBuf, 8, nChunks * dim);
      if (state.ready) {
        el.loaderDetail.textContent = "мгновенный + Nemotron 3.5";
      }
      return true;
    } catch (err) {
      console.warn("Индекс Nemotron 3.5 недоступен, используется локальный режим:", err);
      return false;
    }
  }

  async function loadSearchIndex() {
    const expectedTotalBytes = 19.5 * 1024 * 1024;
    const loadedPerFile = [0, 0, 0, 0, 0];
    const tStart = performance.now();

    function updateProgress(idx, bytes) {
      loadedPerFile[idx] = bytes;
      const sum = loadedPerFile.reduce((a, b) => a + b, 0);
      const pct = Math.min(96, Math.max(5, Math.round((sum / expectedTotalBytes) * 100)));
      el.progressFill.style.width = `${pct}%`;
      el.loaderDetail.textContent = `${(sum / 1048576).toFixed(1)} МБ загружено`;
    }

    try {
      // Запускаем подгрузку матрицы Nemotron 3.5 параллельно
      state.nemoReadyPromise = loadNemoIndex();

      const [meta, vocab, tokBuf, chunkBuf, lexIndex] = await Promise.all([
        cachedGzJson("data/meta.json.gz", (b) => updateProgress(0, b)),
        cachedGzJson("data/vocab.json.gz", (b) => updateProgress(1, b)),
        cachedGzArrayBuffer("data/tok_emb.bin.gz", (b) => updateProgress(2, b)),
        cachedGzArrayBuffer("data/chunk_emb.bin.gz", (b) => updateProgress(3, b)),
        cachedGzJson("data/lex_index.json.gz", (b) => updateProgress(4, b)),
      ]);

      state.meta = meta;
      state.maxPieceLen = vocab.max_len || 16;
      state.unkId = vocab.unk_id ?? 1;

      // Словарь Unigram
      const pMap = new Map();
      const pieces = vocab.pieces;
      for (let i = 0; i < pieces.length; i++) {
        pMap.set(pieces[i][0], [i, pieces[i][1]]);
      }
      state.pieceMap = pMap;

      // Токенные эмбеддинги: header <II (vocabCount, dim) + scales_f16 + q_int8
      const tokDv = new DataView(tokBuf);
      const vocabCount = tokDv.getUint32(0, true);
      const dim = tokDv.getUint32(4, true);
      state.dim = dim;

      const scales = new Float32Array(vocabCount);
      for (let i = 0; i < vocabCount; i++) {
        scales[i] = decodeFloat16(tokDv.getUint16(8 + i * 2, true));
      }
      state.tokScales = scales;
      const tokInt8Offset = 8 + vocabCount * 2;
      state.tokInt8 = new Int8Array(tokBuf, tokInt8Offset, vocabCount * dim);

      // Эмбеддинги фрагментов: header <II (nChunks, dim) + int8(nChunks * dim)
      const chunkDv = new DataView(chunkBuf);
      const nChunks = chunkDv.getUint32(0, true);
      state.chunkInt8 = new Int8Array(chunkBuf, 8, nChunks * dim);

      // Типизированные массивы для мгновенной фильтрации
      state.chunkVol = Uint8Array.from(meta.chunks.vol);
      state.chunkNotes = Uint8Array.from(meta.chunks.notes);
      state.workLower = meta.works.map((w) => w[3].toLowerCase().replace(/ё/g, "е"));
      state.lexIndex = lexIndex;
      state.ready = true;

      const loadMs = Math.round(performance.now() - tStart);
      // Обновляем UI готовности
      el.progressFill.style.width = "100%";
      el.progressTrack.hidden = true;
      el.loaderBox.classList.add("ready");
      el.loaderText.innerHTML =
        `Индекс готов за <strong>${loadMs} мс</strong>: <strong>${meta.total_chunks.toLocaleString("ru-RU")}</strong> смысловых фрагментов ` +
        `(<strong>${meta.main_chunks.toLocaleString("ru-RU")}</strong> — основной текст В. И. Ленина) · 55 томов`;
      el.loaderDetail.textContent = state.nemoInt8 ? "мгновенный + Nemotron 3.5" : "подключение Nemotron 3.5…";
      el.searchSubmitBtn.disabled = false;
      el.searchSubmitBtn.textContent = "Найти";

      buildVolumesSidebar();

      // Если в адресной строке передан запрос (#q=...), выполняем его сразу
      applyHashState();
    } catch (err) {
      console.error(err);
      el.loaderText.textContent = "Не удалось загрузить поисковый индекс: " + err.message;
      el.loaderDetail.textContent = "ошибка";
    }
  }

  // ─────────────────────────── Кодировщик запроса (Unigram + Matryoshka 128d) ───────────────────────────
  function normalizeForUnigram(query) {
    let s = query.normalize("NFKC");
    s = s.replace(ASCII_PUNCT_RE, " $& ");
    s = s.replace(/\s+/g, " ").trim();
    if (!s) return "";
    return "▁" + s.replace(/ /g, "▁");
  }

  function encodeQuery128(query) {
    const s = normalizeForUnigram(query);
    const dim = state.dim;
    const out = new Float32Array(dim);
    if (!s) return out;

    const n = s.length;
    const maxLen = state.maxPieceLen;
    const pMap = state.pieceMap;
    const unkId = state.unkId;

    const dpScore = new Float64Array(n + 1).fill(-1e18);
    const dpPrev = new Int32Array(n + 1).fill(-1);
    const dpTok = new Int32Array(n + 1).fill(unkId);
    dpScore[0] = 0.0;

    for (let i = 0; i < n; i++) {
      const base = dpScore[i];
      if (base <= -1e17) continue;
      const limit = Math.min(n, i + maxLen);
      let matchedSingle = false;
      for (let end = i + 1; end <= limit; end++) {
        const sub = s.slice(i, end);
        const hit = pMap.get(sub);
        if (hit !== undefined) {
          if (end === i + 1) matchedSingle = true;
          const sc = base + hit[1];
          if (sc > dpScore[end]) {
            dpScore[end] = sc;
            dpPrev[end] = i;
            dpTok[end] = hit[0];
          }
        }
      }
      if (!matchedSingle) {
        const fallback = base - 13.51793;
        if (fallback > dpScore[i + 1]) {
          dpScore[i + 1] = fallback;
          dpPrev[i + 1] = i;
          dpTok[i + 1] = unkId;
        }
      }
    }

    const ids = [];
    let cur = n;
    while (cur > 0) {
      if (dpTok[cur] !== unkId) {
        ids.push(dpTok[cur]);
      }
      cur = dpPrev[cur];
      if (cur < 0) break;
    }
    ids.reverse();
    if (ids.length === 0) return out;

    const tokInt8 = state.tokInt8;
    const tokScales = state.tokScales;
    for (let k = 0; k < ids.length; k++) {
      const tid = ids[k];
      const scale = tokScales[tid] / 127.0;
      const baseOff = tid * dim;
      for (let d = 0; d < dim; d++) {
        out[d] += tokInt8[baseOff + d] * scale;
      }
    }

    let normSq = 0.0;
    const invCount = 1.0 / ids.length;
    for (let d = 0; d < dim; d++) {
      out[d] *= invCount;
      normSq += out[d] * out[d];
    }
    if (normSq > 0) {
      const invNorm = 1.0 / Math.sqrt(normSq);
      for (let d = 0; d < dim; d++) {
        out[d] *= invNorm;
      }
    }
    return out;
  }

  // ─────────────────────────── Поиск по всем 55 томам ───────────────────────────
  function parseVolumeFilter() {
    const preset = el.volPresetSelect.value;
    const spec = preset === "custom" ? el.volCustomInput.value.trim() : preset;
    if (!spec) return null;
    const allowed = new Uint8Array(56);
    let any = false;
    for (const rawPart of spec.split(",")) {
      const part = rawPart.trim();
      if (!part) continue;
      if (part.includes("-")) {
        const [aStr, bStr] = part.split("-", 2);
        const a = parseInt(aStr, 10);
        const b = parseInt(bStr, 10);
        if (!Number.isNaN(a) && !Number.isNaN(b)) {
          for (let v = Math.max(1, Math.min(a, b)); v <= Math.min(55, Math.max(a, b)); v++) {
            allowed[v] = 1;
            any = true;
          }
        }
      } else {
        const v = parseInt(part, 10);
        if (!Number.isNaN(v) && v >= 1 && v <= 55) {
          allowed[v] = 1;
          any = true;
        }
      }
    }
    return any ? allowed : null;
  }

  function extractQueryStems(query, stemLen = 7, minWordLen = 4) {
    const norm = query.toLowerCase().replace(/ё/g, "е");
    const matches = norm.match(WORD_RE) || [];
    const stems = new Set();
    for (const w of matches) {
      if (w.length >= minWordLen && !/^\d+$/.test(w)) {
        stems.add(w.slice(0, stemLen));
      }
    }
    return Array.from(stems);
  }

  function isQuotedPhrase(q) {
    const s = q.trim();
    return s.length >= 3 && (
      (s.startsWith('"') && s.endsWith('"')) ||
      (s.startsWith("«") && s.endsWith("»"))
    );
  }

  function extractQueryWords(query, minLen = 1) {
    const norm = query.toLowerCase().replace(/ё/g, "е");
    const matches = norm.match(WORD_RE) || [];
    return matches.filter((w) => w.length >= minLen);
  }

  function buildExactPhraseRegex(query) {
    const words = extractQueryWords(query, 1);
    if (words.length === 0) return null;
    const parts = words.map((w) => escapeRegex(w).replace(/е/g, "[её]"));
    return new RegExp(`(^|[^0-9a-zа-яё])(${parts.join("[^0-9a-zа-яё]+")})(?=$|[^0-9a-zа-яё])`, "i");
  }

  function makeResultItem(cid, finalScore, semRankMap, lexRankMap, isExact = false, nemoCos = null) {
    const sem = semRankMap.get(cid);
    const lex = lexRankMap.get(cid);
    const wid = state.meta.chunks.work[cid];
    return {
      cid,
      vol: state.chunkVol[cid],
      page: state.meta.chunks.page[cid],
      line: state.meta.chunks.line[cid],
      workId: wid,
      workTitle: state.meta.works[wid][3],
      isNotes: state.chunkNotes[cid] === 1,
      localIdx: state.meta.chunks.lidx[cid],
      score: finalScore,
      semCos: sem ? sem[1] : null,
      nemoCos,
      hasLex: Boolean(lex),
      isExact,
    };
  }

  async function fetchNemoQueryVector(query, signal) {
    const normKey = query.trim().toLowerCase().replace(/\s+/g, " ");
    if (state.nemoVecCache.has(normKey)) {
      return { vec: state.nemoVecCache.get(normKey), cached: true };
    }
    const resp = await fetch(NEMO_WORKER_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ q: query }),
      signal,
    });
    if (!resp.ok) {
      throw new Error(`Worker HTTP ${resp.status}`);
    }
    const data = await resp.json();
    if (!Array.isArray(data.v)) {
      throw new Error("Bad worker response");
    }
    const vec = Float32Array.from(data.v);
    state.nemoVecCache.set(normKey, vec);
    return { vec, cached: Boolean(data.cached) };
  }

  function rankWithNemotron(qVec256, query, effectiveMode, limit, mask, semRankMap, lexRankMap, exactCidSet) {
    const t0 = performance.now();
    const nChunks = state.meta.total_chunks;
    const dim = state.nemoDim;
    const nInt8 = state.nemoInt8;
    const workIds = state.meta.chunks.work;

    const qScaled = new Float32Array(dim);
    for (let d = 0; d < dim; d++) qScaled[d] = qVec256[d] / 127.0;

    const nemoScores = new Float32Array(nChunks);
    const validIds = [];
    for (let cid = 0; cid < nChunks; cid++) {
      if (!mask[cid]) continue;
      let dot = 0.0;
      const off = cid * dim;
      for (let d = 0; d < dim; d++) {
        dot += nInt8[off + d] * qScaled[d];
      }
      nemoScores[cid] = dot;
      validIds.push(cid);
    }

    validIds.sort((a, b) => nemoScores[b] - nemoScores[a]);
    const nemoTopN = Math.max(limit * 12, 180);
    const nemoRankMap = new Map();
    const take = Math.min(nemoTopN, validIds.length);
    for (let r = 0; r < take; r++) {
      const cid = validIds[r];
      nemoRankMap.set(cid, [r + 1, nemoScores[cid]]);
    }

    if (effectiveMode === "nemo") {
      const items = validIds.slice(0, limit).map((cid) =>
        makeResultItem(cid, nemoScores[cid], semRankMap, lexRankMap, exactCidSet.has(cid), nemoScores[cid])
      );
      return { items, ms: performance.now() - t0 };
    }

    // Гибридное слияние: точная фраза + Nemotron 3.5 (основной смысловой сигнал) + лексика + локальный вектор
    const rrfK = 45.0;
    const titleStems = extractQueryStems(query, 5, 4);
    const union = new Set([
      ...exactCidSet,
      ...nemoRankMap.keys(),
      ...lexRankMap.keys(),
      ...Array.from(semRankMap.keys()).slice(0, 60),
    ]);

    const scored = [];
    let exactRankPos = 0;
    for (const cid of union) {
      let sc = 0.0;
      if (exactCidSet.has(cid)) {
        exactRankPos++;
        sc += 3.0 / (10.0 + exactRankPos);
      }
      const nm = nemoRankMap.get(cid);
      if (nm) {
        sc += 1.65 / (rrfK + nm[0]) + Math.max(0, nm[1]) * 0.025;
      }
      const lex = lexRankMap.get(cid);
      if (lex) {
        sc += 1.0 / (rrfK + lex[0]);
      }
      const sem = semRankMap.get(cid);
      if (sem) {
        sc += 0.35 / (rrfK + sem[0]);
      }
      if (titleStems.length > 0) {
        const wt = state.workLower[workIds[cid]];
        let th = 0;
        for (const st of titleStems) {
          if (wt.includes(st)) th++;
        }
        if (th > 0) sc += 0.005 * th;
      }
      scored.push([sc, cid]);
    }

    scored.sort((a, b) => b[0] - a[0]);
    const items = scored.slice(0, limit).map(([finalSc, cid]) =>
      makeResultItem(cid, finalSc, semRankMap, lexRankMap, exactCidSet.has(cid), nemoScores[cid])
    );
    return { items, ms: performance.now() - t0 };
  }

  function runSearchEngine(query, mode, limit, volAllowed, withNotes) {
    const t0 = performance.now();
    const nChunks = state.meta.total_chunks;
    const dim = state.dim;
    const chunkVol = state.chunkVol;
    const chunkNotes = state.chunkNotes;
    const workIds = state.meta.chunks.work;
    const effectiveMode = isQuotedPhrase(query) ? "exact" : mode;

    // 1. Маска допустимых фрагментов
    const mask = new Uint8Array(nChunks);
    for (let i = 0; i < nChunks; i++) {
      if (!withNotes && chunkNotes[i] !== 0) continue;
      if (volAllowed && !volAllowed[chunkVol[i]]) continue;
      mask[i] = 1;
    }

    // 2. Семантическое ранжирование (косинусная близость 128d)
    const semTopN = Math.max(limit * 10, 160);
    const semRankMap = new Map(); // cid -> [rank1, cos]

    if (effectiveMode === "semantic" || effectiveMode === "hybrid" || effectiveMode === "nemo") {
      const qVec = encodeQuery128(query);
      const qScaled = new Float32Array(dim);
      for (let d = 0; d < dim; d++) qScaled[d] = qVec[d] / 127.0;

      const cInt8 = state.chunkInt8;
      const semScores = new Float32Array(nChunks);
      const validIds = [];

      for (let cid = 0; cid < nChunks; cid++) {
        if (!mask[cid]) continue;
        let dot = 0.0;
        const off = cid * dim;
        for (let d = 0; d < dim; d++) {
          dot += cInt8[off + d] * qScaled[d];
        }
        semScores[cid] = dot;
        validIds.push(cid);
      }

      validIds.sort((a, b) => semScores[b] - semScores[a]);
      const take = Math.min(semTopN, validIds.length);
      for (let r = 0; r < take; r++) {
        const cid = validIds[r];
        semRankMap.set(cid, [r + 1, semScores[cid]]);
      }
    }

    // 3. Словарное ранжирование по инвертированному индексу 7-буквенных основ
    const lexRankMap = new Map(); // cid -> [rank1, score]
    const fullStemHits = [];      // фрагменты, содержащие ВСЕ длинные основы запроса
    const stems7 = extractQueryStems(query, 7, 4);
    let indexedStemsCount = 0;

    if (effectiveMode === "lexical" || effectiveMode === "hybrid" || effectiveMode === "exact") {
      const lexAcc = new Map();
      const lexHits = new Map();
      for (const st of stems7) {
        const deltas = state.lexIndex[st];
        if (!deltas) continue;
        indexedStemsCount++;
        const df = deltas.length;
        const idf = Math.log(1 + nChunks / df);
        let cid = 0;
        for (let k = 0; k < df; k++) {
          cid = k === 0 ? deltas[0] : cid + deltas[k];
          if (mask[cid]) {
            lexAcc.set(cid, (lexAcc.get(cid) || 0) + idf);
            lexHits.set(cid, (lexHits.get(cid) || 0) + 1);
          }
        }
      }

      if (indexedStemsCount > 0) {
        for (const [cid, cnt] of lexHits.entries()) {
          if (cnt === indexedStemsCount) {
            fullStemHits.push(cid);
          }
          if (cnt > 1) {
            const bonus = cnt === indexedStemsCount ? 8.0 : 0.0;
            lexAcc.set(cid, lexAcc.get(cid) * (1 + 0.65 * (cnt - 1)) + bonus);
          }
        }
      }

      // Дополнительная проверка совпадения в названиях работ (для коротких слов 3+ буквы)
      const shortStems = extractQueryStems(query, 5, 3);
      if (shortStems.length > 0 && effectiveMode !== "exact") {
        for (let cid = 0; cid < nChunks; cid++) {
          if (!mask[cid]) continue;
          const wTitle = state.workLower[workIds[cid]];
          let hits = 0;
          for (const st of shortStems) {
            if (wTitle.includes(st)) hits++;
          }
          if (hits > 0) {
            lexAcc.set(cid, (lexAcc.get(cid) || 0) + hits * 2.2);
          }
        }
      }

      const lexCands = Array.from(lexAcc.entries());
      lexCands.sort((a, b) => b[1] - a[1]);
      const takeLex = Math.min(Math.max(limit * 12, 240), lexCands.length);
      for (let r = 0; r < takeLex; r++) {
        lexRankMap.set(lexCands[r][0], [r + 1, lexCands[r][1]]);
      }
      fullStemHits.sort((a, b) => (lexAcc.get(b) || 0) - (lexAcc.get(a) || 0));
    }

    // 4. Итоговое слияние (RRF в гибридном режиме)
    const scored = [];
    if (effectiveMode === "semantic" || effectiveMode === "nemo") {
      for (const [cid, [, cos]] of semRankMap.entries()) {
        scored.push([cos, cid]);
      }
    } else if (effectiveMode === "lexical" || effectiveMode === "exact") {
      for (const [cid, [, lsc]] of lexRankMap.entries()) {
        scored.push([lsc, cid]);
      }
    } else {
      const rrfK = 50.0;
      const titleStems = extractQueryStems(query, 5, 4);
      const union = new Set([...semRankMap.keys(), ...lexRankMap.keys()]);
      for (const cid of union) {
        let sc = 0.0;
        const sem = semRankMap.get(cid);
        const lex = lexRankMap.get(cid);
        if (sem) {
          sc += 1.15 / (rrfK + sem[0]) + Math.max(0, sem[1]) * 0.016;
        }
        if (lex) {
          sc += 1.05 / (rrfK + lex[0]);
        }
        if (titleStems.length > 0) {
          const wt = state.workLower[workIds[cid]];
          let th = 0;
          for (const st of titleStems) {
            if (wt.includes(st)) th++;
          }
          if (th > 0) sc += 0.0045 * th;
        }
        scored.push([sc, cid]);
      }
    }

    scored.sort((a, b) => b[0] - a[0]);
    const topItems = scored.slice(0, limit).map(([finalScore, cid]) =>
      makeResultItem(cid, finalScore, semRankMap, lexRankMap, false)
    );

    return {
      items: topItems,
      effectiveMode,
      fullStemHits,
      indexedStemsCount,
      mask,
      semRankMap,
      lexRankMap,
      elapsedMs: performance.now() - t0,
    };
  }

  // ─────────────────────────── Загрузка текстов тома (ленивый кэш + IndexedDB) ───────────────────────────
  function loadVolumeTexts(vol) {
    if (!state.volCache.has(vol)) {
      const vStr = String(vol).padStart(2, "0");
      const p = cachedGzJson(`data/vols/v${vStr}.json.gz`);
      state.volCache.set(vol, p);
    }
    return state.volCache.get(vol);
  }

  // ─────────────────────────── Подсветка совпадений и рендер ───────────────────────────
  function escapeHtml(str) {
    return str
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function escapeRegex(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function highlightHtml(text, query) {
    const safe = escapeHtml(text);
    if (!query) return safe;

    const allWords = extractQueryWords(query, 1);
    if (allWords.length >= 2) {
      const phraseParts = allWords.map((w) => escapeRegex(w).replace(/е/g, "[её]"));
      const phraseRe = new RegExp(`(^|[^0-9a-zа-яё])(${phraseParts.join("[^0-9a-zа-яё]+")})(?=$|[^0-9a-zа-яё])`, "gi");
      if (phraseRe.test(safe)) {
        phraseRe.lastIndex = 0;
        return safe.replace(phraseRe, "$1<mark>$2</mark>");
      }
    }

    const rawStems = extractQueryStems(query, 5, 3);
    if (rawStems.length === 0) return safe;

    // Учитываем замену е/ё при подсветке
    const patterns = rawStems.map((st) =>
      escapeRegex(st).replace(/е/g, "[её]") + "[а-яёa-z0-9]*"
    );
    const re = new RegExp(`(${patterns.join("|")})`, "gi");
    return safe.replace(re, "<mark>$1</mark>");
  }

  async function renderResultsItems(items, query, summaryHtml) {
    el.resultsSummary.hidden = false;
    if (items.length === 0) {
      el.resultsSummary.innerHTML = `<span>По запросу «<strong>${escapeHtml(query)}</strong>» ничего не найдено. Попробуйте гибридный или глубокий смысловой режим.</span>`;
      el.resultsContainer.innerHTML = "";
      return;
    }

    el.resultsSummary.innerHTML = summaryHtml;

    const neededVols = Array.from(new Set(items.map((it) => it.vol)));
    try {
      await Promise.all(neededVols.map((v) => loadVolumeTexts(v)));
    } catch (err) {
      el.resultsContainer.innerHTML = `<div class="result-card">Ошибка загрузки текста тома: ${escapeHtml(err.message)}</div>`;
      return;
    }

    const htmlParts = [];
    for (let idx = 0; idx < items.length; idx++) {
      const it = items[idx];
      const volTexts = await loadVolumeTexts(it.vol);
      const fullText = volTexts[it.localIdx] || "";
      const citeStr = `В. И. Ленин. ПСС, 5-е изд., т. ${it.vol}, с. ${it.page}`;

      const badges = [];
      if (it.isExact) {
        badges.push(`<span class="badge badge-exact">точная фраза</span>`);
      }
      if (it.nemoCos !== null && it.nemoCos !== undefined) {
        badges.push(`<span class="badge badge-nemo" title="NVIDIA Nemotron 3.5 (256d)">Nemotron: ${it.nemoCos.toFixed(3)}</span>`);
      } else if (it.semCos !== null) {
        badges.push(`<span class="badge badge-sem" title="Локальная близость векторов">смысл: ${it.semCos.toFixed(3)}</span>`);
      }
      if (it.hasLex && !it.isExact) {
        badges.push(`<span class="badge badge-lex">словарное совпадение</span>`);
      }
      if (it.isNotes) {
        badges.push(`<span class="badge badge-notes">справочный аппарат</span>`);
      }

      htmlParts.push(`
        <article class="result-card">
          <div class="card-head">
            <div class="card-cite">
              <span class="rank-num">#${idx + 1}</span>
              <span class="vol-pill">Том ${it.vol}, с. ${it.page}</span>
              <span class="work-title">${escapeHtml(it.workTitle)}</span>
            </div>
            <div class="badges">${badges.join("")}</div>
          </div>
          <div class="card-text">${highlightHtml(fullText, query)}</div>
          <div class="card-actions">
            <button type="button" class="btn-sm js-open-reader" data-vol="${it.vol}" data-lidx="${it.localIdx}" data-cid="${it.cid}">
              Читать в контексте тома
            </button>
            <button type="button" class="btn-sm js-copy-cite" data-cite="${escapeHtml(citeStr)} (${escapeHtml(it.workTitle)})" data-cid="${it.cid}">
              Скопировать цитату
            </button>
          </div>
        </article>
      `);
    }
    el.resultsContainer.innerHTML = htmlParts.join("");
  }

  async function executeSearch(updateUrl = true) {
    if (!state.ready) return;
    const query = el.queryInput.value.trim();
    el.clearQueryBtn.hidden = query.length === 0;
    if (!query) {
      el.resultsSummary.hidden = true;
      el.resultsContainer.innerHTML = "";
      return;
    }

    if (state.abortCtrl) {
      state.abortCtrl.abort();
      state.abortCtrl = null;
    }
    const seq = ++state.searchSeq;

    state.lastQuery = query;
    const mode = el.modeSelect.value;
    const limit = parseInt(el.limitSelect.value, 10) || 15;
    const volAllowed = parseVolumeFilter();
    const withNotes = el.withNotesCheck.checked;

    if (updateUrl) {
      const params = new URLSearchParams();
      params.set("q", query);
      if (mode !== "hybrid") params.set("m", mode);
      if (withNotes) params.set("notes", "1");
      history.replaceState(null, "", `#${params.toString()}`);
    }

    // ЭТАП 1: Мгновенный локальный расчёт (< 50 мс)
    const res = runSearchEngine(query, mode, limit, volAllowed, withNotes);
    let items = res.items;
    const { effectiveMode, fullStemHits, indexedStemsCount, mask, semRankMap, lexRankMap } = res;
    const exactCidSet = new Set();

    // Проверка точного вхождения фразы по текстам кандидатов (для фраз из 2+ слов или режима exact)
    const phraseRe = buildExactPhraseRegex(query);
    const qWords = extractQueryWords(query, 1);
    if (phraseRe && effectiveMode !== "semantic" && effectiveMode !== "nemo" && (qWords.length >= 2 || effectiveMode === "exact")) {
      let candsToCheck = [];
      if (indexedStemsCount > 0) {
        const candSet = new Set([
          ...fullStemHits.slice(0, effectiveMode === "exact" ? 400 : 80),
          ...items.map((it) => it.cid),
        ]);
        candsToCheck = Array.from(candSet);
      } else if (effectiveMode === "exact") {
        for (let cid = 0; cid < state.meta.total_chunks; cid++) {
          if (mask[cid]) candsToCheck.push(cid);
        }
      }

      if (candsToCheck.length > 0) {
        const candVols = Array.from(new Set(candsToCheck.map((cid) => state.chunkVol[cid])));
        try {
          await Promise.all(candVols.map((v) => loadVolumeTexts(v)));
          const exactMatchedItems = [];
          for (const cid of candsToCheck) {
            const vTexts = await loadVolumeTexts(state.chunkVol[cid]);
            const txt = vTexts[state.meta.chunks.lidx[cid]] || "";
            const wTitle = state.meta.works[state.meta.chunks.work[cid]][3];
            if (phraseRe.test(txt) || phraseRe.test(wTitle)) {
              exactCidSet.add(cid);
              exactMatchedItems.push(makeResultItem(cid, 1000.0, semRankMap, lexRankMap, true));
            }
          }
          if (seq !== state.searchSeq) return;
          if (effectiveMode === "exact") {
            items = exactMatchedItems.slice(0, limit);
          } else if (exactMatchedItems.length > 0) {
            const rest = items.filter((it) => !exactCidSet.has(it.cid));
            items = [...exactMatchedItems, ...rest].slice(0, limit);
          }
        } catch (err) {
          console.error(err);
        }
      } else if (effectiveMode === "exact") {
        items = [];
      }
    }

    const wantsNemo = effectiveMode === "hybrid" || effectiveMode === "nemo";
    const stage1Note = wantsNemo
      ? `<span>Мгновенный ответ: <strong>${res.elapsedMs.toFixed(1)} мс</strong> · уточнение Nemotron 3.5…</span>`
      : `<span>Расчёт по 55 томам: <strong>${res.elapsedMs.toFixed(1)} мс</strong></span>`;

    await renderResultsItems(
      items,
      query,
      `<span>Показаны лучшие <strong>${items.length}</strong> совпадений по запросу «<strong>${escapeHtml(query)}</strong>»</span>${stage1Note}`
    );
    if (seq !== state.searchSeq || !wantsNemo) return;

    // ЭТАП 2: Глубокое контекстное уточнение через NVIDIA Nemotron 3.5 (256d)
    const ctrl = new AbortController();
    state.abortCtrl = ctrl;
    try {
      const tNemo0 = performance.now();
      const [, qData] = await Promise.all([
        state.nemoReadyPromise,
        fetchNemoQueryVector(query, ctrl.signal),
      ]);
      if (seq !== state.searchSeq || !state.nemoInt8) return;

      const nemoRes = rankWithNemotron(
        qData.vec, query, effectiveMode, limit, mask, semRankMap, lexRankMap, exactCidSet
      );
      const totalNemoMs = performance.now() - tNemo0;
      const cacheTag = qData.cached ? "кэш Edge" : "API";
      await renderResultsItems(
        nemoRes.items,
        query,
        `<span>Найдено <strong>${nemoRes.items.length}</strong> лучших совпадений по запросу «<strong>${escapeHtml(query)}</strong>»</span>` +
          `<span>Мгновенно: <strong>${res.elapsedMs.toFixed(0)} мс</strong> · Nemotron 3.5 (${cacheTag}): <strong>${totalNemoMs.toFixed(0)} мс</strong></span>`
      );
    } catch (err) {
      if (err.name === "AbortError") return;
      console.warn("Nemotron 3.5 недоступен, сохранены мгновенные результаты:", err);
      if (seq === state.searchSeq && items.length > 0) {
        el.resultsSummary.innerHTML =
          `<span>Показаны лучшие <strong>${items.length}</strong> совпадений по запросу «<strong>${escapeHtml(query)}</strong>»</span>` +
          `<span>Автономный расчёт по 55 томам: <strong>${res.elapsedMs.toFixed(1)} мс</strong></span>`;
      }
    }
  }

  // ─────────────────────────── Модальное окно чтения тома ───────────────────────────
  async function openReader(vol, focusLocalIdx) {
    if (!state.ready) return;
    el.readerBackdrop.hidden = false;
    document.body.style.overflow = "hidden";
    el.readerBody.innerHTML = "<p>Загрузка текста тома…</p>";

    const volInfo = state.meta.vols[vol - 1]; // [vol, subtitle, startChunkId, count]
    const totalInVol = volInfo[3];
    const windowRadius = 4;
    const startIdx = Math.max(0, focusLocalIdx - windowRadius);

    state.readerVol = vol;
    state.readerStartIdx = startIdx;
    state.readerFocusIdx = focusLocalIdx;

    await renderReaderWindow();
  }

  async function renderReaderWindow() {
    const vol = state.readerVol;
    const volInfo = state.meta.vols[vol - 1];
    const startGlobalId = volInfo[2];
    const totalInVol = volInfo[3];
    const pageSize = 10;

    const startLocal = Math.max(0, Math.min(state.readerStartIdx, Math.max(0, totalInVol - 1)));
    const endLocal = Math.min(totalInVol, startLocal + pageSize);
    state.readerStartIdx = startLocal;

    const volTexts = await loadVolumeTexts(vol);
    const focusGlobal = startGlobalId + (state.readerFocusIdx ?? startLocal);
    const focusWorkTitle = state.meta.works[state.meta.chunks.work[focusGlobal]][3];

    el.readerMeta.textContent = `Том ${vol} (${volInfo[1] || "ПССЛ, 5-е изд."})`;
    el.readerTitle.textContent = focusWorkTitle;
    el.readerRangeInfo.textContent = `Фрагменты ${startLocal + 1}–${endLocal} из ${totalInVol}`;
    el.readerPrevBtn.disabled = startLocal <= 0;
    el.readerNextBtn.disabled = endLocal >= totalInVol;

    const blocks = [];
    for (let lidx = startLocal; lidx < endLocal; lidx++) {
      const gid = startGlobalId + lidx;
      const pg = state.meta.chunks.page[gid];
      const wTitle = state.meta.works[state.meta.chunks.work[gid]][3];
      const isFocus = lidx === state.readerFocusIdx;
      blocks.push(`
        <div class="reader-chunk ${isFocus ? "focus" : ""}" id="rchunk-${lidx}">
          <div class="reader-chunk-meta">
            <span><strong>${escapeHtml(wTitle)}</strong></span>
            <span>Том ${vol}, печатная с. ${pg}</span>
          </div>
          <div style="white-space: pre-line;">${highlightHtml(volTexts[lidx] || "", state.lastQuery)}</div>
        </div>
      `);
    }
    el.readerBody.innerHTML = blocks.join("");

    const focusEl = document.getElementById(`rchunk-${state.readerFocusIdx}`);
    if (focusEl) {
      focusEl.scrollIntoView({ block: "center" });
    } else {
      el.readerBody.scrollTop = 0;
    }
  }

  function closeReader() {
    el.readerBackdrop.hidden = true;
    document.body.style.overflow = "";
  }

  // ─────────────────────────── Вкладка «Все 55 томов» ───────────────────────────
  function buildVolumesSidebar() {
    const parts = [];
    for (const [vol, subtitle] of state.meta.vols) {
      parts.push(`
        <button type="button" class="vol-item ${vol === state.selectedVolTab ? "active" : ""}" data-vol="${vol}">
          <span>Том ${vol}</span>
          <span class="vol-sub">${escapeHtml(subtitle)}</span>
        </button>
      `);
    }
    el.volsSidebar.innerHTML = parts.join("");
    renderVolumeDetail(state.selectedVolTab);
  }

  function renderVolumeDetail(vol) {
    state.selectedVolTab = vol;
    for (const btn of el.volsSidebar.querySelectorAll(".vol-item")) {
      btn.classList.toggle("active", parseInt(btn.dataset.vol, 10) === vol);
    }

    const volInfo = state.meta.vols[vol - 1];
    const startGid = volInfo[2];
    const count = volInfo[3];

    // Собираем уникальные работы тома с индексом их первого фрагмента
    const seenWork = new Set();
    const volWorks = [];
    for (let lidx = 0; lidx < count; lidx++) {
      const gid = startGid + lidx;
      const wid = state.meta.chunks.work[gid];
      if (!seenWork.has(wid)) {
        seenWork.add(wid);
        const w = state.meta.works[wid]; // [vol, page, line, title]
        volWorks.push({
          wid,
          title: w[3],
          page: w[1],
          isNotes: state.chunkNotes[gid] === 1,
          firstLocalIdx: lidx,
        });
      }
    }

    el.volDetail.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:baseline; flex-wrap:wrap; gap:10px;">
        <div>
          <div class="brand-kicker">ПССЛ · 5-е издание</div>
          <h2 style="margin:2px 0 4px; font-family:var(--font-serif);">Том ${vol}. ${escapeHtml(volInfo[1])}</h2>
          <div style="font-size:0.86rem; color:var(--text-muted);">
            Разделов и произведений: <strong>${volWorks.length}</strong> · смысловых фрагментов: <strong>${count}</strong>
          </div>
        </div>
        <button type="button" class="btn-sm" id="readVolFromStartBtn">Читать том с начала</button>
      </div>
      <input type="search" id="volWorksFilter" class="works-filter" placeholder="Быстрый фильтр по названиям работ в томе ${vol}…">
      <div id="volWorksList"></div>
    `;

    const listEl = document.getElementById("volWorksList");
    const filterInput = document.getElementById("volWorksFilter");
    document.getElementById("readVolFromStartBtn").addEventListener("click", () => openReader(vol, 0));

    function drawWorks(needle) {
      const norm = needle.trim().toLowerCase().replace(/ё/g, "е");
      const filtered = norm
        ? volWorks.filter((w) => w.title.toLowerCase().replace(/ё/g, "е").includes(norm))
        : volWorks;
      if (filtered.length === 0) {
        listEl.innerHTML = `<p style="color:var(--text-muted); font-size:0.9rem;">В томе ${vol} нет заголовков, содержащих «${escapeHtml(needle)}».</p>`;
        return;
      }
      listEl.innerHTML = filtered
        .map(
          (w) => `
          <div class="work-row" data-lidx="${w.firstLocalIdx}">
            <span>${escapeHtml(w.title)} ${w.isNotes ? '<span class="badge badge-notes">справ.</span>' : ""}</span>
            <span class="work-row-page">с. ${w.page}</span>
          </div>
        `
        )
        .join("");
    }

    drawWorks("");
    filterInput.addEventListener("input", () => drawWorks(filterInput.value));
    listEl.addEventListener("click", (ev) => {
      const row = ev.target.closest(".work-row");
      if (row) {
        openReader(vol, parseInt(row.dataset.lidx, 10));
      }
    });
  }

  // ─────────────────────────── Навигация и события ───────────────────────────
  function switchTab(tabName) {
    for (const btn of el.navTabs) {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    }
    el.tabSearch.hidden = tabName !== "search";
    el.tabVolumes.hidden = tabName !== "volumes";
    el.tabResearch.hidden = tabName !== "research";
  }

  function applyHashState() {
    const raw = window.location.hash.replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    const q = params.get("q");
    const m = params.get("m");
    const notes = params.get("notes");
    if (m && ["hybrid", "nemo", "semantic", "lexical", "exact"].includes(m)) {
      el.modeSelect.value = m;
    }
    if (notes === "1") {
      el.withNotesCheck.checked = true;
    }
    if (q) {
      switchTab("search");
      el.queryInput.value = q;
      executeSearch(false);
    }
  }

  function bindEvents() {
    for (const btn of el.navTabs) {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    }

    el.searchForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      executeSearch(true);
    });

    el.queryInput.addEventListener("input", () => {
      el.clearQueryBtn.hidden = el.queryInput.value.length === 0;
    });

    el.clearQueryBtn.addEventListener("click", () => {
      el.queryInput.value = "";
      el.clearQueryBtn.hidden = true;
      el.resultsSummary.hidden = true;
      el.resultsContainer.innerHTML = "";
      history.replaceState(null, "", window.location.pathname + window.location.search);
      el.queryInput.focus();
    });

    for (const chip of document.querySelectorAll(".chip")) {
      chip.addEventListener("click", () => {
        el.queryInput.value = chip.dataset.q;
        executeSearch(true);
      });
    }

    el.volPresetSelect.addEventListener("change", () => {
      const isCustom = el.volPresetSelect.value === "custom";
      el.volCustomInput.hidden = !isCustom;
      if (isCustom) {
        el.volCustomInput.focus();
      } else if (el.queryInput.value.trim()) {
        executeSearch(true);
      }
    });

    el.volCustomInput.addEventListener("change", () => {
      if (el.queryInput.value.trim()) executeSearch(true);
    });
    el.modeSelect.addEventListener("change", () => {
      if (el.queryInput.value.trim()) executeSearch(true);
    });
    el.limitSelect.addEventListener("change", () => {
      if (el.queryInput.value.trim()) executeSearch(true);
    });
    el.withNotesCheck.addEventListener("change", () => {
      if (el.queryInput.value.trim()) executeSearch(true);
    });

    // Кнопки внутри карточек выдачи
    el.resultsContainer.addEventListener("click", async (ev) => {
      const readerBtn = ev.target.closest(".js-open-reader");
      if (readerBtn) {
        const vol = parseInt(readerBtn.dataset.vol, 10);
        const lidx = parseInt(readerBtn.dataset.lidx, 10);
        openReader(vol, lidx);
        return;
      }

      const copyBtn = ev.target.closest(".js-copy-cite");
      if (copyBtn) {
        const cid = parseInt(copyBtn.dataset.cid, 10);
        const vol = state.chunkVol[cid];
        const lidx = state.meta.chunks.lidx[cid];
        const volTexts = await loadVolumeTexts(vol);
        const quote = `«${volTexts[lidx]}» — ${copyBtn.dataset.cite}`;
        try {
          await navigator.clipboard.writeText(quote);
          const orig = copyBtn.textContent;
          copyBtn.textContent = "Скопировано ✓";
          setTimeout(() => { copyBtn.textContent = orig; }, 1600);
        } catch (_) {
          // запасной вариант без буфера
        }
      }
    });

    // Сайдбар томов
    el.volsSidebar.addEventListener("click", (ev) => {
      const item = ev.target.closest(".vol-item");
      if (item) {
        renderVolumeDetail(parseInt(item.dataset.vol, 10));
      }
    });

    // Управление модальным окном чтения
    el.closeReaderBtn.addEventListener("click", closeReader);
    el.readerBackdrop.addEventListener("click", (ev) => {
      if (ev.target === el.readerBackdrop) closeReader();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && !el.readerBackdrop.hidden) closeReader();
    });

    el.readerPrevBtn.addEventListener("click", () => {
      state.readerStartIdx = Math.max(0, state.readerStartIdx - 10);
      state.readerFocusIdx = -1;
      renderReaderWindow();
    });
    el.readerNextBtn.addEventListener("click", () => {
      state.readerStartIdx += 10;
      state.readerFocusIdx = -1;
      renderReaderWindow();
    });

    window.addEventListener("hashchange", applyHashState);
  }

  initTheme();
  bindEvents();
  loadSearchIndex();
})();
