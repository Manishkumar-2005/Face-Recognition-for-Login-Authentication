const MAX_CAPTURE_WIDTH = 480;
const JPEG_QUALITY = 0.6;

async function startCamera(videoElement, statusElement) {
    try {
        const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' }, audio: false });
        videoElement.srcObject = stream;
        await videoElement.play();
        if (statusElement) {
            statusElement.textContent = 'Camera is active. Center your face in the frame.';
        }
    } catch (error) {
        if (statusElement) {
            statusElement.textContent = 'Camera access failed. Please allow camera permission.';
        }
        throw error;
    }
}

function frameToDataUrl(videoElement, canvasElement) {
    const context = canvasElement.getContext('2d');
    const sourceWidth = videoElement.videoWidth;
    const sourceHeight = videoElement.videoHeight;

    if (!sourceWidth || !sourceHeight) {
        return '';
    }

    const targetWidth = Math.min(sourceWidth, MAX_CAPTURE_WIDTH);
    const scale = targetWidth / sourceWidth;
    const targetHeight = Math.max(1, Math.round(sourceHeight * scale));

    canvasElement.width = targetWidth;
    canvasElement.height = targetHeight;
    context.drawImage(videoElement, 0, 0, canvasElement.width, canvasElement.height);
    return canvasElement.toDataURL('image/jpeg', JPEG_QUALITY);
}

function captureFrame(videoElement, canvasElement, hiddenInput, previewElement, statusElement) {
    const dataUrl = frameToDataUrl(videoElement, canvasElement);
    hiddenInput.value = dataUrl;
    if (previewElement) {
        previewElement.src = dataUrl;
        previewElement.classList.remove('d-none');
    }
    if (statusElement) {
        statusElement.textContent = 'Frame captured. You can submit now.';
    }
}

function bindAutoCaptureOnSubmit(formElement, videoElement, canvasElement, hiddenInput, statusElement) {
    formElement.addEventListener('submit', (event) => {
        if (!videoElement.videoWidth || !videoElement.videoHeight) {
            event.preventDefault();
            if (statusElement) {
                statusElement.textContent = 'Camera is not ready yet. Please wait a second and try again.';
            }
            return;
        }

        hiddenInput.value = frameToDataUrl(videoElement, canvasElement);
        if (statusElement) {
            statusElement.textContent = 'Analyzing live camera frame...';
        }
    });
}

function sleep(milliseconds) {
    return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

async function captureFrameSequence(videoElement, canvasElement, frameCount, intervalMs) {
    const frames = [];

    for (let index = 0; index < frameCount; index += 1) {
        frames.push(frameToDataUrl(videoElement, canvasElement));
        if (index < frameCount - 1) {
            await sleep(intervalMs);
        }
    }

    return frames;
}

function bindLivenessChallengeOnSubmit(
    formElement,
    videoElement,
    canvasElement,
    hiddenInput,
    livenessFramesInput,
    livenessChallengeInput,
    statusElement,
    livenessPromptElement,
) {
    let isSubmitting = false;

    formElement.addEventListener('submit', async (event) => {
        if (isSubmitting) {
            event.preventDefault();
            return;
        }

        if (!videoElement.videoWidth || !videoElement.videoHeight) {
            event.preventDefault();
            if (statusElement) {
                statusElement.textContent = 'Camera is not ready yet. Please wait a second and try again.';
            }
            return;
        }

        event.preventDefault();
        isSubmitting = true;

        const submitButton = formElement.querySelector('button[type="submit"]');
        if (submitButton) {
            submitButton.disabled = true;
        }

        if (statusElement) {
            const challengeText = livenessPromptElement ? livenessPromptElement.textContent : 'liveness challenge';
            statusElement.textContent = `Recording frames for ${challengeText} Keep looking at the camera.`;
        }

        try {
            const frames = await captureFrameSequence(videoElement, canvasElement, 6, 220);
            hiddenInput.value = frames[frames.length - 1] || '';
            livenessFramesInput.value = JSON.stringify(frames);

            if (!livenessChallengeInput.value) {
                throw new Error('Liveness challenge is missing.');
            }

            if (statusElement) {
                statusElement.textContent = 'Validating liveness and face match...';
            }

            formElement.submit();
        } catch (error) {
            isSubmitting = false;
            if (submitButton) {
                submitButton.disabled = false;
            }
            if (statusElement) {
                statusElement.textContent = 'Could not capture liveness frames. Please retry.';
            }
        }
    });
}

window.FaceCamera = {
    startCamera,
    captureFrame,
    bindAutoCaptureOnSubmit,
    bindLivenessChallengeOnSubmit,
};
