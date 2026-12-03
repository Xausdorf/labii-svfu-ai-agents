import { createApp } from "vue";
import "./fonts.css";
import "./student-submission.css";
import "./themes/opal.css";
import StudentSubmission from "./components/StudentSubmission.vue";
import { installOpalTrail } from "./opal-trail.js";

const app = createApp(StudentSubmission);
app.mount("#submission-app");
app.onUnmount(installOpalTrail(document.querySelector(".student-page")));
