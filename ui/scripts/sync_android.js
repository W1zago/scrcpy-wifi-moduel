// Копіює спільну тему (tailwind.css, анімації motion.* і шрифти) з ui/renderer в assets Android-застосунку,
// щоб телефон і ПК виглядали однаково. Запуск: npm run build:android (входить у npm run build).
const fs = require('fs');
const path = require('path');

const src = path.join(__dirname, '..', 'renderer');
const dst = path.join(__dirname, '..', '..', 'android', 'app', 'src', 'main', 'assets', 'web');

fs.mkdirSync(path.join(dst, 'fonts'), { recursive: true });
for (const f of ['tailwind.css', 'motion.css', 'motion.js']) fs.copyFileSync(path.join(src, f), path.join(dst, f));
for (const old of fs.readdirSync(path.join(dst, 'fonts'))) fs.unlinkSync(path.join(dst, 'fonts', old));
for (const f of fs.readdirSync(path.join(src, 'fonts'))) {
  fs.copyFileSync(path.join(src, 'fonts', f), path.join(dst, 'fonts', f));
}
console.log(`android assets/web: tailwind.css, motion.css/js + ${fs.readdirSync(path.join(dst, 'fonts')).length} файлів шрифтів`);
