/* NOVA AI Studios — small progressive enhancement only. */
(function () {
  "use strict";

  function qs(selector, root) {
    return (root || document).querySelector(selector);
  }

  function qsa(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  var header = qs(".site-header");
  if (header) {
    var onScroll = function () {
      header.classList.toggle("is-scrolled", window.scrollY > 8);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });

    var navButton = qs("[data-public-nav-toggle]");
    if (navButton) {
      navButton.addEventListener("click", function () {
        var open = header.classList.toggle("site-header__nav-open");
        navButton.setAttribute("aria-expanded", open ? "true" : "false");
      });
      qsa(".site-nav a", header).forEach(function (link) {
        link.addEventListener("click", function () {
          header.classList.remove("site-header__nav-open");
          navButton.setAttribute("aria-expanded", "false");
        });
      });
    }
  }

  var sidebar = qs("[data-sidebar]");
  var overlay = qs("[data-overlay]");
  var menuButton = qs("[data-menu-toggle]");
  var closeButton = qs("[data-sidebar-close]");

  function setSidebar(open) {
    if (!sidebar) return;
    sidebar.classList.toggle("is-open", open);
    if (overlay) {
      overlay.classList.toggle("is-visible", open);
      overlay.setAttribute("aria-hidden", open ? "false" : "true");
    }
    if (menuButton) menuButton.setAttribute("aria-expanded", open ? "true" : "false");
    document.body.style.overflow = open && window.innerWidth < 1024 ? "hidden" : "";
    if (open && closeButton) closeButton.focus();
  }

  if (menuButton) {
    menuButton.addEventListener("click", function () {
      setSidebar(!sidebar.classList.contains("is-open"));
    });
  }
  if (closeButton) closeButton.addEventListener("click", function () { setSidebar(false); });
  if (overlay) overlay.addEventListener("click", function () { setSidebar(false); });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      setSidebar(false);
      qsa(".user-menu[open]").forEach(function (item) { item.removeAttribute("open"); });
    }
  });

  window.addEventListener("resize", function () {
    if (window.innerWidth >= 1024) setSidebar(false);
  });

  qsa("[data-password-toggle]").forEach(function (button) {
    button.addEventListener("click", function () {
      var targetId = button.getAttribute("data-password-toggle");
      var input = document.getElementById(targetId);
      if (!input) return;
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-label", show ? "Hide password" : "Show password");
      button.setAttribute("aria-pressed", show ? "true" : "false");
      var label = qs(".sr-only", button);
      if (label) label.textContent = show ? "Hide password" : "Show password";
    });
  });

  qsa(".user-menu").forEach(function (menu) {
    document.addEventListener("click", function (event) {
      if (menu.hasAttribute("open") && !menu.contains(event.target)) {
        menu.removeAttribute("open");
      }
    });
  });

  qsa("form[data-single-submit]").forEach(function (form) {
    form.addEventListener("submit", function () {
      var submit = form.querySelector("[type=submit]");
      if (submit) {
        window.setTimeout(function () { submit.setAttribute("aria-busy", "true"); }, 0);
      }
    });
  });

  qsa("[data-confirm]").forEach(function (element) {
    element.addEventListener("click", function (event) {
      if (!window.confirm(element.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });
})();
