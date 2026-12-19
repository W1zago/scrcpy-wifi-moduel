// Копіює спільну тему (tailwind.css і шрифти) з ui/renderer в assets Android-застосунку,
// щоб телефон і ПК виглядали однаково. Запуск: npm run build:android (входить у npm run build).
const fs = require('fs');
const path = require('path');

const src = path.join(__dirname, '..', 'renderer');
const dst = path.join(__dirname, '..', '..', 'android', 'app', 'src', 'main', 'assets', 'web');

fs.mkdirSync(path.join(dst, 'fonts'), { recursive: true });
fs.copyFileSync(path.join(src, 'tailwind.css'), path.join(dst, 'tailwind.css'));
for (const old of fs.readdirSync(path.join(dst, 'fonts'))) fs.unlinkSync(path.join(dst, 'fonts', old));
for (const f of fs.readdirSync(path.join(src, 'fonts'))) {
  fs.copyFileSync(path.join(src, 'fonts', f), path.join(dst, 'fonts', f));
}
console.log(`android assets/web: tailwind.css + ${fs.readdirSync(path.join(dst, 'fonts')).length} файлів шрифтів`);
