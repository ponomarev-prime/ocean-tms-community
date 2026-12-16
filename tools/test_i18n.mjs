import fs from 'node:fs';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import vm from 'node:vm';
const require=createRequire(new URL('../frontend/package.json',import.meta.url));
const ts=require('typescript'),{build}=require('esbuild');
const {parseTemplate}=await import(require.resolve('@angular/compiler'));
const src=new URL('../frontend/src/',import.meta.url);
const catalog=JSON.parse(fs.readFileSync(new URL('i18n/ru.json',src),'utf8'));
const brand=JSON.parse(fs.readFileSync(new URL('i18n/brand.json',src),'utf8'));
const checked=new Set();
function template(source,name){
  const result=parseTemplate(source,name,{preserveWhitespaces:true});
  assert.ok(!result.errors?.length,result.errors?.map(e=>String(e)).join('\n'));
  function visit(n){
    if(['Text','BoundText'].includes(n.constructor.name)){
      const raw=source.slice(n.sourceSpan.start.offset,n.sourceSpan.end.offset).replace(/{{[\s\S]*?}}/g,'');
      assert.ok(!/[\p{L}\p{N}]/u.test(raw),`Hardcoded template text in ${name}: ${raw}`);
    }
    for(const a of n.attributes||[])if(['aria-label','aria-description','title','placeholder','alt','matTooltip','label'].includes(a.name))assert.equal(a.value.trim(),'',`Hardcoded ${a.name} in ${name}`);
    for(const child of n.children||[])visit(child);
  }result.nodes.forEach(visit);
}
for(const name of fs.readdirSync(src)){
  if(name.endsWith('.css')){
    const css=fs.readFileSync(new URL(name,src),'utf8').replace(/\/\*[\s\S]*?\*\//g,'');
    for(const match of css.matchAll(/\bcontent\s*:\s*(['"])(.*?)\1/g))assert.ok(!/[\p{L}\p{N}]/u.test(match[2]),`Hardcoded CSS content in ${name}`);
  }
  if(name.endsWith('.html')&&name!=='index.html')template(fs.readFileSync(new URL(name,src),'utf8'),name);
  if(!name.endsWith('.ts'))continue;
  const source=fs.readFileSync(new URL(name,src),'utf8'),ast=ts.createSourceFile(name,source,ts.ScriptTarget.Latest,true);
  function visit(n){
    if(ts.isPropertyAssignment(n)&&n.name.getText(ast)==='template'){template(n.initializer.text,name);return;}
    if(ts.isStringLiteral(n)||ts.isNoSubstitutionTemplateLiteral(n))assert.ok(!/[А-Яа-яЁё]/.test(n.text),`Hardcoded string in ${name}:${ast.getLineAndCharacterOfPosition(n.pos).line+1}`);
    ts.forEachChild(n,visit);
  }visit(ast);
  // Includes Angular expression calls in external/inline templates.
}
for(const file of fs.readdirSync(src).filter(n=>/\.(html|ts)$/.test(n))){
 const s=fs.readFileSync(new URL(file,src),'utf8');
 for(const match of s.matchAll(/\bt\('([^']+)'/g)){assert.ok(Object.hasOwn(catalog,match[1]),`Missing ${match[1]} in ${file}`);checked.add(match[1]);}
}
for(const [key,value] of Object.entries(catalog)){assert.ok(value.trim(),`Empty ${key}`);assert.ok(!/<\/?(?:script|iframe|img|b|strong)\b/i.test(value),`HTML in ${key}`);}
const built=await build({entryPoints:[new URL('i18n/messages.ts',src).pathname],bundle:true,write:false,format:'cjs',platform:'node'});
const module={exports:{}};const document={documentElement:{lang:''},title:''};
vm.runInNewContext(built.outputFiles[0].text,{module,exports:module.exports,document});
const {t,formatMessage,initializePresentation}=module.exports;
assert.equal(formatMessage('{value} / {value}',{value:'{brand} <script>'}),'{brand} <script> / {brand} <script>');
assert.equal(formatMessage('{n} / {value}',{n:0,value:null}),'0 / ');
assert.throws(()=>formatMessage('{missing}',{}),/Missing message parameter/);
assert.throws(()=>t('not-a-key'),/Missing message/);
for(const key of checked){const args={};for(const m of catalog[key].matchAll(/\{([a-zA-Z][a-zA-Z0-9_]*)\}/g))args[m[1]]='SYNTHETIC';assert.equal(typeof t(key,args),'string');}
initializePresentation();assert.equal(document.title,brand.name+' '+brand.suffix);assert.equal(document.documentElement.lang,'ru');
// Rebranding is configuration only: use a different name in the bundle without
// changing one component/template. Do not modify user content.
const alternate=built.outputFiles[0].text.replaceAll(JSON.stringify(brand.name),JSON.stringify('Synthetic Brand'));
const alt={exports:{}};vm.runInNewContext(alternate,{module:alt,exports:alt.exports,document});
assert.equal(alt.exports.brand.fullName,'Synthetic Brand '+brand.suffix);
assert.equal(alt.exports.formatMessage('Project: {name}',{name:'Atlas user content'}),'Project: Atlas user content');
console.log(`Localization checks passed: ${checked.size} UI message keys, template/attribute/string guards, interpolation, missing keys, brand config, document language.`);
