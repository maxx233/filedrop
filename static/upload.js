const CHUNK_SIZE = 5 * 1024 * 1024; // 5MB

// UPLOAD_BASE_URL must be set before this script loads, e.g.:
//   /s/{id}              (public upload shares)
//   /admin/shares/{id}   (admin upload on any share)
const BASE = UPLOAD_BASE_URL;

const dropZone = document.getElementById("drop-zone");
const fileInput = document.getElementById("file-input");
const fileList = document.getElementById("file-list");
const uploadBtn = document.getElementById("upload-btn");
const uploadStatus = document.getElementById("upload-status");
const overallProgress = document.getElementById("overall-progress");
const overallBar = document.getElementById("overall-bar");
const overallPct = document.getElementById("overall-pct");

let selectedFiles = [];

// --- Drop zone events ---

dropZone.addEventListener("click", () => fileInput.click());

dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drop-active");
});

dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("drop-active");
});

dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("drop-active");
    addFiles(e.dataTransfer.files);
});

fileInput.addEventListener("change", () => {
    addFiles(fileInput.files);
    fileInput.value = "";
});

function addFiles(newFiles) {
    for (const f of newFiles) {
        selectedFiles.push(f);
    }
    renderFileList();
}

function renderFileList() {
    fileList.innerHTML = "";
    selectedFiles.forEach((f, i) => {
        const div = document.createElement("div");
        div.className = "bg-gray-50 rounded px-3 py-2 text-sm";
        div.innerHTML = `
            <div class="flex justify-between items-center">
                <div>
                    <span class="font-medium">${escapeHtml(f.name)}</span>
                    <span class="text-gray-400 ml-1">${formatSize(f.size)}</span>
                </div>
                <div class="flex items-center gap-2">
                    <span id="pct-${i}" class="text-xs text-gray-400 hidden">0%</span>
                    <button class="text-red-500 hover:text-red-700" data-index="${i}">&times;</button>
                </div>
            </div>
            <div class="w-full bg-gray-200 rounded-full h-1.5 mt-1 hidden" id="progress-${i}">
                <div class="bg-blue-600 h-1.5 rounded-full transition-all" style="width: 0%"></div>
            </div>
        `;
        div.querySelector("button").addEventListener("click", () => {
            selectedFiles.splice(i, 1);
            renderFileList();
        });

        fileList.appendChild(div);
    });
    uploadBtn.classList.toggle("hidden", selectedFiles.length === 0);
}

// --- Upload logic ---

uploadBtn.addEventListener("click", startUpload);

let totalBytes = 0;
let uploadedBytes = 0;

async function startUpload() {
    uploadBtn.disabled = true;
    uploadBtn.textContent = "Uploading...";
    uploadBtn.classList.add("opacity-50");
    uploadStatus.classList.remove("hidden");

    totalBytes = selectedFiles.reduce((sum, f) => sum + f.size, 0);
    uploadedBytes = 0;

    if (selectedFiles.length > 1 && overallProgress) {
        overallProgress.classList.remove("hidden");
        updateOverall();
    }

    let completed = 0;
    const total = selectedFiles.length;

    for (let i = 0; i < selectedFiles.length; i++) {
        const file = selectedFiles[i];
        uploadStatus.textContent = `Uploading ${i + 1} of ${total}: ${file.name}`;

        const progressBar = document.getElementById(`progress-${i}`);
        const pctLabel = document.getElementById(`pct-${i}`);
        if (progressBar) progressBar.classList.remove("hidden");
        if (pctLabel) pctLabel.classList.remove("hidden");

        try {
            await uploadFile(file, i);
            completed++;
        } catch (err) {
            uploadStatus.textContent = `Error uploading ${file.name}: ${err.message}`;
            uploadStatus.className = "text-sm text-center mt-4 text-red-600";
            uploadBtn.disabled = false;
            uploadBtn.textContent = "Retry";
            uploadBtn.classList.remove("opacity-50");
            return;
        }
    }

    uploadStatus.textContent = `${completed} file(s) uploaded successfully!`;
    uploadStatus.className = "text-sm text-center mt-4 text-green-600";
    if (overallProgress) overallProgress.classList.add("hidden");
    selectedFiles = [];
    renderFileList();
    uploadBtn.classList.add("hidden");

    setTimeout(() => location.reload(), 1500);
}

function updateOverall() {
    if (!overallBar || !overallPct) return;
    const pct = totalBytes > 0 ? Math.round((uploadedBytes / totalBytes) * 100) : 0;
    overallBar.style.width = pct + "%";
    overallPct.textContent = pct + "%";
}

async function uploadFile(file, fileIndex) {
    // 1. Init
    const initRes = await fetch(`${BASE}/upload/init`, { method: "POST" });
    if (!initRes.ok) throw new Error("Failed to initialize upload");
    const { upload_id } = await initRes.json();

    // 2. Send chunks
    const totalChunks = Math.ceil(file.size / CHUNK_SIZE);
    let fileBytesUploaded = 0;

    for (let i = 0; i < totalChunks; i++) {
        const start = i * CHUNK_SIZE;
        const end = Math.min(start + CHUNK_SIZE, file.size);
        const chunkSize = end - start;
        const blob = file.slice(start, end);

        const form = new FormData();
        form.append("upload_id", upload_id);
        form.append("chunk_index", i);
        form.append("chunk", blob);

        const res = await fetch(`${BASE}/upload/chunk`, { method: "POST", body: form });
        if (!res.ok) throw new Error(`Chunk ${i} failed`);

        fileBytesUploaded += chunkSize;
        uploadedBytes += chunkSize;

        // Per-file progress
        const filePct = Math.round((fileBytesUploaded / file.size) * 100);
        const bar = document.querySelector(`#progress-${fileIndex} div`);
        if (bar) bar.style.width = filePct + "%";
        const pctLabel = document.getElementById(`pct-${fileIndex}`);
        if (pctLabel) pctLabel.textContent = filePct + "%";

        updateOverall();
    }

    // 3. Complete
    const completeRes = await fetch(`${BASE}/upload/complete`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ upload_id, filename: file.name, total_chunks: totalChunks }),
    });
    if (!completeRes.ok) throw new Error("Failed to complete upload");
}

// --- Utils ---

function formatSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KB";
    if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + " MB";
    return (bytes / 1073741824).toFixed(2) + " GB";
}

function escapeHtml(s) {
    const div = document.createElement("div");
    div.textContent = s;
    return div.innerHTML;
}
