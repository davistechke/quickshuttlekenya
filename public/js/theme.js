// Light/dark theme switcher. Applied immediately (before paint) via the inline
// snippet in <head>, then this file wires up any .theme-toggle buttons on the page.
(function () {
  var THEME_KEY = 'qs_theme';

  window.getTheme = function () {
    return localStorage.getItem(THEME_KEY) || 'light';
  };

  window.applyTheme = function (theme) {
    if (theme === 'dark') {
      document.documentElement.setAttribute('data-theme', 'dark');
    } else {
      document.documentElement.removeAttribute('data-theme');
    }
  };

  window.setTheme = function (theme) {
    localStorage.setItem(THEME_KEY, theme);
    window.applyTheme(theme);
    document.querySelectorAll('.theme-toggle .thumb').forEach(function (el) {
      el.textContent = theme === 'dark' ? '\u2600' : '\u263D';
    });
  };

  window.toggleTheme = function () {
    window.setTheme(window.getTheme() === 'dark' ? 'light' : 'dark');
  };

  // Markup for a toggle switch. `withLabel` shows a text label next to it (sidebar);
  // omit it for compact spots like the public nav.
  window.themeToggleHtml = function (withLabel) {
    var theme = window.getTheme();
    var icon = theme === 'dark' ? '\u2600' : '\u263D';
    return (
      '<button type="button" class="theme-toggle" onclick="toggleTheme()" aria-label="Toggle dark mode">' +
        (withLabel ? '<span class="label">' + (theme === 'dark' ? 'Dark mode' : 'Light mode') + '</span>' : '') +
        '<span class="track"><span class="thumb">' + icon + '</span></span>' +
      '</button>'
    );
  };

  // Re-apply on load in case the inline head snippet was skipped for any reason.
  window.applyTheme(window.getTheme());

  // ---------- Password show/hide ----------
  // Wrap a password <input> with this markup (or use passwordFieldHtml() to
  // generate it) to get a clickable eye icon that toggles the input's visibility.
  var EYE_OPEN =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8Z"/><circle cx="12" cy="12" r="3"/></svg>';
  var EYE_OFF =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-7 0-11-8-11-8a21.6 21.6 0 0 1 5.06-6.06M9.9 4.24A10.94 10.94 0 0 1 12 4c7 0 11 8 11 8a21.6 21.6 0 0 1-2.61 3.94"/>' +
    '<path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><path d="M1 1l22 22"/></svg>';

  // Generates a full password field: `<div class="password-field">` wrapping the
  // input and the eye-toggle button. attrs is a plain object of extra input
  // attributes (e.g. { required: true, autocomplete: 'current-password' }).
  window.passwordFieldHtml = function (id, attrs) {
    attrs = attrs || {};
    var attrStr = Object.keys(attrs)
      .map(function (k) { return attrs[k] === true ? k : k + '="' + attrs[k] + '"'; })
      .join(' ');
    return (
      '<div class="password-field">' +
        '<input type="password" id="' + id + '" ' + attrStr + '>' +
        '<button type="button" class="password-toggle" onclick="togglePasswordVisibility(this)" aria-label="Show password">' + EYE_OPEN + '</button>' +
      '</div>'
    );
  };

  window.togglePasswordVisibility = function (btn) {
    var input = btn.previousElementSibling;
    if (!input) return;
    var nowShowing = input.type === 'password';
    input.type = nowShowing ? 'text' : 'password';
    btn.innerHTML = nowShowing ? EYE_OFF : EYE_OPEN;
    btn.setAttribute('aria-label', nowShowing ? 'Hide password' : 'Show password');
  };
})();
