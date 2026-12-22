/* Frontend deployment configuration for Netlify / Render / Capacitor / Offline modes. */
window.SASS_CONFIG = window.SASS_CONFIG || {
  // For Netlify + Render deployment:
  // Option 1 (Recommended): Keep API_BASE as "" and set your Render URL inside netlify.toml [[redirects]].
  // Option 2: Set API_BASE directly to your Render backend URL, e.g. "https://vemu-smart-assignment-api.onrender.com".
  API_BASE: ""
};
