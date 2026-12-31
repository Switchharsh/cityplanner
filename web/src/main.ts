export function appTitle(): string {
  return "Metro Evolver";
}

if (typeof document !== "undefined") {
  const app = document.querySelector<HTMLElement>("#app");
  if (app) {
    app.textContent = appTitle();
  }
}
