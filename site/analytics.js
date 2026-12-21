// Google Analytics 4.
// The property's Measurement ID starts with "G-"; leave it empty to turn analytics off.
// Events are sent only from the production host and not from pages marked data-analytics="off".
const GA_MEASUREMENT_ID = "G-J7T76RN197";
const GA_HOST = "wmbiglaw.com";

window.dataLayer = window.dataLayer || [];
window.gtag = function gtag() { window.dataLayer.push(arguments); };
if (GA_MEASUREMENT_ID && location.hostname === GA_HOST &&
    document.currentScript?.dataset.analytics !== "off") {
  const script = document.createElement("script");
  script.async = true;
  script.src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(GA_MEASUREMENT_ID);
  document.head.append(script);
  window.gtag("js", new Date());
  window.gtag("config", GA_MEASUREMENT_ID);
}
