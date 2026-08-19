export class CameraService extends EventTarget {
  constructor(config) {
    super();
    this.config = config;
    this.videoElement = null;
    this.stream = null;
  }

  async start(videoElement) {
    this.videoElement = videoElement;

    const constraints = {
      video: {
        width: { ideal: this.config.width },
        height: { ideal: this.config.height },
        frameRate: { ideal: this.config.targetFps },
      },
      audio: false,
    };

    try {
      this.stream = await navigator.mediaDevices.getUserMedia(constraints);
    } catch (err) {
      this.dispatchEvent(new CustomEvent("error", { detail: err }));
      throw err;
    }

    videoElement.srcObject = this.stream;

    await new Promise((resolve) => {
      videoElement.onloadedmetadata = () => {
        videoElement.play();
        resolve();
      };
    });

    const [track] = this.stream.getVideoTracks();
    track.addEventListener("ended", () => {
      this.dispatchEvent(new CustomEvent("disconnected"));
    });
  }

  stop() {
    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
      this.stream = null;
    }
  }

  isActive() {
    return !!this.stream && this.stream.active;
  }
}
