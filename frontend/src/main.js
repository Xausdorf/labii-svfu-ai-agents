import { createApp } from "vue";
import "./fonts.css";
import App from "./App.vue";
import { installOpalTrail } from "./opal-trail.js";
import "./style.css";
import "./themes/glass.css";
import "./themes/opal.css";
import "./themes/low-vision.css";
import "./calendar-colors.css";

const app = createApp(App);
app.mount("#app");
app.onUnmount(installOpalTrail(document.querySelector(".app-shell")));
