/** A member of staff opened a page that their role doesn't allow. */

import { $ } from "./dom.js";
import { pageLinks } from "./pages.js";
import { address, AS } from "./places.js";

pageLinks([]);
$("#to-start").href = address("/staff", AS, "");
if (AS) $("#help").textContent = "You're trying this as a test user. Pick another one on the start page to see what they can do.";
