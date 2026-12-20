// Test-only responses for Next/font. No network font files are required.
module.exports = new Proxy({}, { get: (_obj, url) =>
  typeof url === "string" && url.startsWith("https://fonts.googleapis.com/")
    ? "@font-face { font-family: '" + (url.includes("Poppins") ? "Poppins" : "Inter") + "'; font-style: normal; font-weight: 100 900; src: local('Arial'); }"
    : undefined
});
