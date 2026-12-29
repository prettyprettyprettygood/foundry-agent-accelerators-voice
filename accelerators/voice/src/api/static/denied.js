/** Somebody opened a page that their role doesn't allow. */

import { $ } from "./dom.js";
import { address, AS, pageLinks } from "./places.js";

pageLinks([], true);
$("#to-start").href = address("/start", AS, "");
$("#to-caller").href = address("/");
if (AS) $("#help").textContent = "You're trying this as a test user. Pick another one on the start page to see what they can do.";
