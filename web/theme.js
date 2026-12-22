// Runs before the page draws, so the right theme shows straight away
const themes = ['dark', 'light', 'system'];
const lightOS = matchMedia('(prefers-color-scheme: light)');
let theme = localStorage.getItem('llarrator-theme') || 'dark';
function applyTheme() {
  const t = theme === 'system' ? (lightOS.matches ? 'light' : 'dark') : theme;
  document.documentElement.dataset.theme = t;
  for (const e of document.querySelectorAll('[data-theme-toggle] span')) e.textContent = 'Theme: ' + theme[0].toUpperCase() + theme.slice(1);
}
applyTheme();
lightOS.addEventListener('change', applyTheme);
addEventListener('DOMContentLoaded', () => {
  applyTheme();
  for (const b of document.querySelectorAll('[data-theme-toggle]')) b.onclick = () => {
    theme = themes[(themes.indexOf(theme) + 1) % 3]; localStorage.setItem('llarrator-theme', theme); applyTheme();
  };
});
