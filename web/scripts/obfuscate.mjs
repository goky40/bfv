import fs from "node:fs";
import path from "node:path";
import JavaScriptObfuscator from "javascript-obfuscator";

const assetsDir = path.resolve("dist", "assets");
if (!fs.existsSync(assetsDir)) {
  console.error("dist/assets not found");
  process.exit(1);
}

const files = fs
  .readdirSync(assetsDir)
  .filter((f) => f.endsWith(".js") && !f.startsWith("vendor-"));
for (const file of files) {
  const fullPath = path.join(assetsDir, file);
  const code = fs.readFileSync(fullPath, "utf8");
  const result = JavaScriptObfuscator.obfuscate(code, {
    compact: true,
    target: "browser-no-eval",
    controlFlowFlattening: false,
    deadCodeInjection: false,
    debugProtection: false,
    disableConsoleOutput: true,
    domainLock: ["goky40.github.io"],
    domainLockRedirectUrl: "https://goky40.github.io/bfv/",
    identifierNamesGenerator: "hexadecimal",
    renameGlobals: false,
    selfDefending: true,
    splitStrings: true,
    splitStringsChunkLength: 8,
    stringArray: true,
    stringArrayCallsTransform: true,
    stringArrayEncoding: ["rc4"],
    stringArrayIndexShift: true,
    stringArrayRotate: true,
    stringArrayShuffle: true,
    stringArrayThreshold: 0.75,
    transformObjectKeys: true,
    unicodeEscapeSequence: false,
  });
  fs.writeFileSync(fullPath, result.getObfuscatedCode(), "utf8");
  console.log(`Obfuscated ${file} (${Math.round(fs.statSync(fullPath).size / 1024)} KB)`);
}
