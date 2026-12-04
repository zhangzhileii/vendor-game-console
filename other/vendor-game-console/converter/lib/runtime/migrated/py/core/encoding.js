// Migrated from py/core/encoding.py. Runtime is Node.js only.
import * as __rt from "../../../compat/runtime.js";
const __file__ = __rt.sourcePath("py/core/encoding.py");
export let encode, json;
json = __rt.modules["json"];
encode = __rt.fn("encode", { names: ["value"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (value) { return __rt.call(__rt.attr(json, "dumps"), [value], __rt.kw([["ensure_ascii", false], ["sort_keys", true], ["separators", __rt.tuple([",", ":"])], ["allow_nan", false]])); return null; });
