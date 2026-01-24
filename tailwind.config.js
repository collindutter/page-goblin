module.exports = {
  content: ["./src/**/*.html"],
  theme: {
    extend: {
      fontFamily: {
        title: ['"Arexa"', "ui-sans-serif", "system-ui", "sans-serif"],
        body: ["Arial", "ui-sans-serif", "system-ui", "sans-serif"],
      },
      scale: {
        102: "1.02",
        105: "1.05",
      },
      borderWidth: {
        3: "3px",
      },
    },
  },
  plugins: [],
};
