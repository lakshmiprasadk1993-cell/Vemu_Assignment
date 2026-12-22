/* Document Scanner & Multi-Page PDF Submission Controller */

window.DocumentScanner = class DocumentScanner {
  constructor(config) {
    this.videoEl = config.videoEl;
    this.cameraBoxEl = config.cameraBoxEl;
    this.pagesGridEl = config.pagesGridEl;
    this.pageCountEl = config.pageCountEl;
    this.enhanceCheckboxEl = config.enhanceCheckboxEl;
    this.pages = []; // array of { dataUrl, rotation }
    this.stream = null;
  }

  async startCamera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      SASS.toast("Live camera API unavailable here; use 'Take Photo / Upload Images' instead.", "error");
      return;
    }
    try {
      this.stopCamera();
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1600 }, height: { ideal: 1200 } },
        audio: false,
      });
      this.videoEl.srcObject = this.stream;
      if (this.cameraBoxEl) this.cameraBoxEl.style.display = "block";
    } catch (err) {
      SASS.toast("Camera access denied or not found: " + err.message, "error");
    }
  }

  stopCamera() {
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
    if (this.videoEl) this.videoEl.srcObject = null;
    if (this.cameraBoxEl) this.cameraBoxEl.style.display = "none";
  }

  captureFromCamera() {
    if (!this.stream || !this.videoEl.videoWidth) {
      SASS.toast("Start the camera first before capturing.", "error");
      return;
    }
    const canvas = document.createElement("canvas");
    canvas.width = this.videoEl.videoWidth;
    canvas.height = this.videoEl.videoHeight;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(this.videoEl, 0, 0);
    const dataUrl = canvas.toDataURL("image/jpeg", 0.9);
    this.pages.push({ dataUrl });
    this.renderPages();
    SASS.toast(`Captured page ${this.pages.length}`, "success");
  }

  async addImageFiles(fileList) {
    const files = Array.from(fileList || []);
    for (const file of files) {
      const dataUrl = await this._readFileAsResizedDataUrl(file, 1600);
      this.pages.push({ dataUrl });
    }
    this.renderPages();
  }

  _readFileAsResizedDataUrl(file, maxDim) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          const scale = Math.min(1, maxDim / Math.max(img.width, img.height));
          const canvas = document.createElement("canvas");
          canvas.width = Math.round(img.width * scale);
          canvas.height = Math.round(img.height * scale);
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
          resolve(canvas.toDataURL("image/jpeg", 0.9));
        };
        img.onerror = reject;
        img.src = reader.result;
      };
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  }

  rotatePage(index) {
    const page = this.pages[index];
    if (!page) return;
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = img.height;
      canvas.height = img.width;
      const ctx = canvas.getContext("2d");
      ctx.translate(canvas.width / 2, canvas.height / 2);
      ctx.rotate(Math.PI / 2);
      ctx.drawImage(img, -img.width / 2, -img.height / 2);
      page.dataUrl = canvas.toDataURL("image/jpeg", 0.9);
      this.renderPages();
    };
    img.src = page.dataUrl;
  }

  movePage(index, delta) {
    const target = index + delta;
    if (target < 0 || target >= this.pages.length) return;
    const tmp = this.pages[index];
    this.pages[index] = this.pages[target];
    this.pages[target] = tmp;
    this.renderPages();
  }

  removePage(index) {
    this.pages.splice(index, 1);
    this.renderPages();
  }

  clear() {
    this.pages = [];
    this.stopCamera();
    this.renderPages();
  }

  renderPages() {
    if (this.pageCountEl) {
      this.pageCountEl.textContent = `${this.pages.length} page(s) ready for PDF`;
    }
    if (!this.pagesGridEl) return;
    this.pagesGridEl.innerHTML = "";
    if (this.pages.length === 0) {
      this.pagesGridEl.innerHTML =
        '<div class="muted" style="grid-column: 1 / -1; font-size: 0.9rem;">No scanned pages yet. Use Camera Capture or Upload Scanned Images above.</div>';
      return;
    }

    this.pages.forEach((p, idx) => {
      const card = document.createElement("div");
      card.className = "scan-page-card";
      card.innerHTML = `
        <div style="font-size:0.78rem; font-weight:700; margin-bottom:5px;">Page ${idx + 1}</div>
        <img src="${p.dataUrl}" alt="Scanned page ${idx + 1}" />
        <div class="scan-page-actions">
          <button type="button" class="btn btn-outline btn-sm" data-act="left" title="Move Left">&larr;</button>
          <button type="button" class="btn btn-outline btn-sm" data-act="rotate" title="Rotate 90&deg;">&#8635;</button>
          <button type="button" class="btn btn-outline btn-sm" data-act="right" title="Move Right">&rarr;</button>
          <button type="button" class="btn btn-danger btn-sm" data-act="del" title="Remove">&times;</button>
        </div>
      `;
      card.querySelector('[data-act="left"]').onclick = () => this.movePage(idx, -1);
      card.querySelector('[data-act="right"]').onclick = () => this.movePage(idx, 1);
      card.querySelector('[data-act="rotate"]').onclick = () => this.rotatePage(idx);
      card.querySelector('[data-act="del"]').onclick = () => this.removePage(idx);
      this.pagesGridEl.appendChild(card);
    });
  }

  async submitScannedPages(assignmentId, replace = false) {
    if (this.pages.length === 0) {
      throw new Error("Please scan or upload at least one page image first.");
    }
    const enhanceScan = this.enhanceCheckboxEl ? this.enhanceCheckboxEl.checked : true;
    return SASS.api(`/api/student/assignments/${assignmentId}/submit`, {
      method: "POST",
      body: {
        base64_pages: this.pages.map((p) => p.dataUrl),
        enhance_scan: enhanceScan,
        replace: Boolean(replace),
      },
    });
  }
};
