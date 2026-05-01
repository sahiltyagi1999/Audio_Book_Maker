const form = document.querySelector("#uploadForm");
const input = document.querySelector("#pdfInput");
const dropzone = document.querySelector("#dropzone");
const fileName = document.querySelector("#fileName");
const providerSelect = document.querySelector("#providerSelect");
const voiceSelect = document.querySelector("#voiceSelect");
const modelField = document.querySelector("#modelField");
const rateInput = document.querySelector("#rateInput");
const rateOutput = document.querySelector("#rateOutput");
const createButton = document.querySelector("#createButton");
const progressPanel = document.querySelector("#progressPanel");
const progressBar = document.querySelector("#progressBar");
const jobState = document.querySelector("#jobState");
const jobMessage = document.querySelector("#jobMessage");
const engineStatus = document.querySelector("#engineStatus");
const downloadLink = document.querySelector("#downloadLink");
const durationHint = document.querySelector("#durationHint");

let pollingTimer = null;
let providers = { elevenlabs: [], local: [] };

function setFileLabel() {
    const file = input.files?.[0];
    fileName.textContent = file ? file.name : "Drop a PDF or browse";
}

function setProgress(job) {
    progressPanel.hidden = false;
    progressBar.style.width = `${job.progress || 0}%`;
    jobState.textContent = job.state;
    jobMessage.textContent = job.error || job.message;
    durationHint.textContent = job.durationHint ? `Estimated length: ${job.durationHint}` : "";
    engineStatus.textContent = job.state === "done" ? "Done" : job.state === "failed" ? "Failed" : "Working";
    jobMessage.classList.toggle("error", job.state === "failed");

    if (job.downloadUrl) {
        downloadLink.href = job.downloadUrl;
        downloadLink.textContent = `Download ${job.fileExt || "audio"}`;
        downloadLink.hidden = false;
    } else {
        downloadLink.hidden = true;
    }
}

function renderVoices(provider) {
    voiceSelect.innerHTML = "";
    const voices = providers[provider] || [];
    voices.forEach((voice) => {
        const option = document.createElement("option");
        option.value = voice.id;
        option.textContent = voice.name;
        voiceSelect.append(option);
    });

    modelField.hidden = provider !== "elevenlabs";
    rateInput.disabled = provider === "elevenlabs";
    rateOutput.textContent = provider === "elevenlabs" ? "auto" : `${rateInput.value} wpm`;
}

async function loadVoices() {
    try {
        const response = await fetch("/api/voices");
        const data = await response.json();
        providers = data.providers || providers;
        if (!providers.elevenlabs?.length) {
            providerSelect.value = "local";
            providerSelect.querySelector("option[value='elevenlabs']").disabled = true;
            if (data.elevenlabsConfigured && data.elevenlabsError) {
                engineStatus.textContent = "ElevenLabs error";
            }
        } else {
            providerSelect.value = data.defaultProvider || "elevenlabs";
        }
        renderVoices(providerSelect.value);
    } catch {
        engineStatus.textContent = "Voices unavailable";
        providerSelect.value = "local";
        renderVoices("local");
    }
}

async function pollJob(jobId) {
    const response = await fetch(`/api/jobs/${jobId}`);
    const job = await response.json();
    setProgress(job);

    if (job.state === "done" || job.state === "failed") {
        clearInterval(pollingTimer);
        pollingTimer = null;
        createButton.disabled = false;
        createButton.textContent = "Create Audiobook";
    }
}

input.addEventListener("change", setFileLabel);

rateInput.addEventListener("input", () => {
    rateOutput.textContent = `${rateInput.value} wpm`;
});

providerSelect.addEventListener("change", () => {
    renderVoices(providerSelect.value);
});

["dragenter", "dragover"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropzone.classList.add("dragging");
    });
});

["dragleave", "drop"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropzone.classList.remove("dragging");
    });
});

dropzone.addEventListener("drop", (event) => {
    const file = event.dataTransfer.files?.[0];
    if (!file) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    setFileLabel();
});

form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!input.files?.[0]) {
        fileName.textContent = "Choose a PDF first";
        return;
    }

    clearInterval(pollingTimer);
    downloadLink.hidden = true;
    createButton.disabled = true;
    createButton.textContent = "Creating...";
    engineStatus.textContent = "Working";

    const body = new FormData(form);
    try {
        const response = await fetch("/api/jobs", { method: "POST", body });
        const job = await response.json();
        if (!response.ok) throw new Error(job.error || "Upload failed");
        setProgress(job);
        pollingTimer = setInterval(() => pollJob(job.id), 1200);
    } catch (error) {
        setProgress({
            state: "failed",
            progress: 100,
            message: "Failed",
            error: error.message,
        });
        createButton.disabled = false;
        createButton.textContent = "Create Audiobook";
    }
});

loadVoices();
