// Plain DOM overlay (same approach as the debug overlay / agent panel)
// guiding the user through the 4-corner pinch calibration.
export class CalibrationPanel {
  constructor(rootElement) {
    this.root = rootElement;
    this._hideTimer = null;
  }

  showStep(cornerLabel, index) {
    clearTimeout(this._hideTimer);
    this.root.style.display = "block";
    this.root.textContent = `Calibração da mesa (${index + 1}/4)\nAponte e pinçe o canto ${cornerLabel} da área.`;
  }

  showDone() {
    this.root.style.display = "block";
    this.root.textContent = "Mesa calibrada!";
    clearTimeout(this._hideTimer);
    this._hideTimer = setTimeout(() => this.hide(), 2000);
  }

  hide() {
    this.root.style.display = "none";
  }
}
