// Google Analytics 4.
// Paste the property's Measurement ID below (it starts with "G-"). Leave it empty to
// turn analytics off. Visits from localhost are never sent.
const GA_MEASUREMENT_ID = "G-J7T76RN197";

window.dataLayer = window.dataLayer || [];
window.gtag = function gtag() { window.dataLayer.push(arguments); };
if (GA_MEASUREMENT_ID && !/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname)) {
  const script = document.createElement("script");
  script.async = true;
  script.src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(GA_MEASUREMENT_ID);
  document.head.append(script);
  window.gtag("js", new Date());
  window.gtag("config", GA_MEASUREMENT_ID);
}
