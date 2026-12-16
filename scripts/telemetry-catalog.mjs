import fs from "node:fs";
import path from "node:path";
import ts from "typescript";
const root = path.resolve(import.meta.dirname, "..");
const source = path.join(root, "apps/web/src");
const files = fs
  .readdirSync(source)
  .filter(
    (n) =>
      n.endsWith(".ts") &&
      !n.endsWith(".test.ts") &&
      !["behavior-telemetry.ts"].includes(n),
  )
  .sort();
const annotate = process.argv.includes("--annotate"),
  check = process.argv.includes("--check");
const previous = fs.existsSync(
  path.join(root, "packages/contracts/src/behavior-catalog.ts"),
)
  ? fs.readFileSync(
      path.join(root, "packages/contracts/src/behavior-catalog.ts"),
      "utf8",
    )
  : "";
const previousControls = previous
  ? JSON.parse(
      previous
        .split("export const BEHAVIOR_CONTROLS = ")[1]
        .split(" as const;")[0],
    )
  : {};
const catalog = {
  ...previousControls,
  page: { label: "页面访问", source: "behavior-telemetry" },
  unmapped: { label: "未登记控件（需补充埋点）", source: "behavior-telemetry" },
};
const choiceLabels = {
  "action.data-refresh": "刷新数据",
  "action.data-logout": "退出登录",
  "action.data-user": "查看用户",
  "action.data-detail": "查看详情",
  "action.data-close": "关闭",
  "action.data-next": "下一页",
  "action.data-prev": "上一页",
  "action.data-reset": "清除筛选",
};
const choices = new Set([
  "true",
  "false",
  "same_issuer",
  "different_issuer",
  "retry",
  "remove",
  "cancel",
  "replace",
  "reselect",
  "reconcile",
  "update",
  "review",
  "generation",
  "qa",
  "integrity",
  "workpapers",
  "overview",
  "users",
  "tasks",
  "timeline",
  "performance",
]);
if (previous) {
  const old = JSON.parse(
    previous
      .split("export const BEHAVIOR_CHOICES = ")[1]
      .split(" as const;")[0],
  );
  for (const token of old) choices.add(token);
}
const failures = [];
const cleanLabel = (s) =>
  s
    .replace(/<[^>]*>/g, " ")
    .replace(/\{\{expr\}\}/g, " ")
    .replace(/&(?:nbsp|amp|lt|gt|quot);/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 100);
for (const name of files) {
  const full = path.join(source, name),
    stem = name.slice(0, -3);
  let text = fs.readFileSync(full, "utf8"),
    seq = Math.max(
      0,
      ...[
        ...fs
          .readFileSync(full, "utf8")
          .matchAll(/data-telemetry-id="[^"]+-(\d+)"/g),
      ].map((m) => Number(m[1])),
    );
  if (annotate) {
    text = text.replace(
      /<([a-z][a-z0-9-]*)\b(?=[^>]*role=["'](?:button|tab|menuitem|switch)["'])(?![^>]*data-telemetry-id)/g,
      (tag, kind) =>
        tag +
        ' data-telemetry-id="' +
        stem +
        "." +
        kind +
        "-" +
        String(++seq).padStart(3, "0") +
        '"',
    );
    text = text.replace(
      /<(a|button|input|select|textarea|form|summary)\b(?![^>]*data-telemetry-id)/g,
      (tag, kind) =>
        tag +
        ' data-telemetry-id="' +
        stem +
        "." +
        kind +
        "-" +
        String(++seq).padStart(3, "0") +
        '"',
    );
    // Runtime-created controls are annotated at their declaration, before business handlers run.
    const ast = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true),
      edits = [];
    function runtime(node) {
      if (
        ts.isVariableDeclaration(node) &&
        ts.isIdentifier(node.name) &&
        node.initializer &&
        ts.isCallExpression(node.initializer) &&
        node.initializer.expression.getText(ast) === "document.createElement"
      ) {
        const kind = node.initializer.arguments[0];
        if (
          kind &&
          ts.isStringLiteral(kind) &&
          [
            "a",
            "button",
            "input",
            "select",
            "textarea",
            "form",
            "summary",
          ].includes(kind.text)
        ) {
          let stmt = node;
          while (stmt && !ts.isVariableStatement(stmt)) stmt = stmt.parent;
          if (
            stmt &&
            !text
              .slice(stmt.end, stmt.end + 500)
              .includes(node.name.text + ".dataset.telemetryId")
          ) {
            const key = stem + ".runtime-" + String(++seq).padStart(3, "0");
            edits.push({
              at: stmt.end,
              code:
                " " +
                node.name.text +
                ".dataset.telemetryId = " +
                JSON.stringify(key) +
                ";",
            });
          }
        }
      }
      ts.forEachChild(node, runtime);
    }
    runtime(ast);
    for (const edit of edits.sort((a, b) => b.at - a.at))
      text = text.slice(0, edit.at) + edit.code + text.slice(edit.at);
    fs.writeFileSync(full, text);
  }
  const ast = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true);
  function inspect(node) {
    let value;
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node))
      value = node.text;
    else if (ts.isTemplateExpression(node))
      value =
        node.head.text +
        node.templateSpans.map((s) => "{{expr}}" + s.literal.text).join("");
    if (value) {
      for (const role of value.matchAll(
        /<[a-z][a-z0-9-]*\b[^>]*\brole=["'](?:button|tab|menuitem|switch)["'][^>]*>/g,
      ))
        if (!role[0].includes("data-telemetry-id="))
          failures.push(
            name + ": untracked role control " + role[0].slice(0, 100),
          );
      for (const hook of value.matchAll(/\bdata-[a-z][a-z0-9-]*/g))
        if (hook[0] !== "data-telemetry-id") choices.add("action." + hook[0]);
      for (const match of value.matchAll(
        /<([a-z][a-z0-9-]*)\b([^>]*?)>/g,
      )) {
        if(!['a','button','input','select','textarea','form','summary'].includes(match[1])&&!/role=["'](?:button|tab|menuitem|switch)["']/.test(match[2])&&!match[2].includes('data-telemetry-id='))continue;
        const id = match[2].match(/data-telemetry-id="([a-z0-9._-]+)"/i)?.[1];
        if (!id) {
          failures.push(name + ": untracked " + match[0].slice(0, 120));
          continue;
        }
        const attrs = match[2];
        const after = value.slice(match.index + match[0].length);
        const content =
          after.split(new RegExp("</" + match[1] + "\\s*>"))[0] ?? "";
        const attrLabel = attrs.match(/(?:aria-label|title)="([^"{}]+)"/)?.[1];
        let label = cleanLabel(
          attrLabel ??
            (match[1] === "input" ||
            match[1] === "select" ||
            match[1] === "textarea"
              ? (attrs.match(/(?:name|data-source-field)="([^"{}]+)"/)?.[1] ??
                "")
              : content),
        );
        if (!label || /[{}]|=>/.test(label))
          label =
            attrs.match(/\bid="([^"{}]+)"/)?.[1] ?? stem + " / " + match[1];
        catalog[id] = { label, source: stem };
      }
      for (const m of value.matchAll(
        /(?:value|data-action|data-upload-action|data-view|data-tab|data-business|data-kind)="([a-z][a-z0-9_-]{0,47})"/g,
      ))
        choices.add(m[1]);
    }
    if (
      ts.isBinaryExpression(node) &&
      node.left.getText(ast).endsWith(".dataset.telemetryId") &&
      ts.isStringLiteral(node.right)
    ) {
      const key = node.right.text;
      if (!catalog[key]) {
        const variable = node.left.getText(ast).split(".")[0],
          tail = text.slice(node.end, node.end + 800),
          literal = tail.match(
            new RegExp(
              variable +
                "\\.textContent\\s*=\\s*[\x27\x22]([^\x27\x22]+)[\x27\x22]",
            ),
          )?.[1];
        catalog[key] = {
          label:
            literal ??
            (variable === "input"
              ? "重新选择上传文件"
              : stem + " / " + variable),
          source: stem,
        };
      }
    }
    if (
      ts.isCallExpression(node) &&
      node.expression.getText(ast) === "button" &&
      node.arguments.length >= 2
    ) {
      const [title, attrs] = node.arguments;
      if (ts.isStringLiteral(title)) {
        const raw = attrs.getText(ast);
        for (const hook of raw.matchAll(/\bdata-[a-z][a-z0-9-]*/g))
          choiceLabels["action." + hook[0]] = title.text;
      }
    }
    if (
      ts.isVariableDeclaration(node) &&
      node.initializer &&
      ts.isCallExpression(node.initializer) &&
      node.initializer.expression.getText(ast) === "document.createElement" &&
      ts.isIdentifier(node.name)
    ) {
      const kind = node.initializer.arguments[0];
      if (
        kind &&
        ts.isStringLiteral(kind) &&
        [
          "a",
          "button",
          "input",
          "select",
          "textarea",
          "form",
          "summary",
        ].includes(kind.text)
      ) {
        let stmt = node;
        while (stmt && !ts.isVariableStatement(stmt)) stmt = stmt.parent;
        if (
          stmt &&
          !text
            .slice(stmt.end, stmt.end + 500)
            .includes(node.name.text + ".dataset.telemetryId")
        )
          failures.push(name + ": untracked runtime control " + node.name.text);
      }
    }
    ts.forEachChild(node, inspect);
  }
  inspect(ast);
}
// Production HTML entry points also contain functional links outside TypeScript templates.
for(const relative of ['apps/web/index.html','apps/web/admin/index.html','apps/web/payment/alipay/return.html']){
 const full=path.join(root,relative),prefix='html.'+relative.replace('apps/web/','').replaceAll('/','.').replace('.html','');let html=fs.readFileSync(full,'utf8');let seq=Math.max(0,...[...html.matchAll(/data-telemetry-id="[^"]+-(\d+)"/g)].map(m=>Number(m[1])));
 if(annotate){html=html.replace(/<(a|button|input|select|textarea|form|summary)\b(?![^>]*data-telemetry-id)/g,(tag,kind)=>tag+' data-telemetry-id="'+prefix+'.'+kind+'-'+(++seq)+'"');fs.writeFileSync(full,html);}
 for(const match of html.matchAll(/<(a|button|input|select|textarea|form|summary)\b([^>]*?)>/g)){
  const id=match[2].match(/data-telemetry-id="([a-z0-9._-]+)"/i)?.[1];if(!id){failures.push(relative+': untracked HTML control '+match[0]);continue;}
  const content=html.slice(match.index+match[0].length).split('</'+match[1]+'>')[0];catalog[id]={label:cleanLabel(content)||relative+' / '+match[1],source:relative};
 }
}
const output =
  "// Generated by scripts/telemetry-catalog.mjs. Static UI labels only; never browser text or user input.\nexport const BEHAVIOR_CONTROLS = " +
  JSON.stringify(Object.fromEntries(Object.entries(catalog).sort()), null, 2) +
  " as const;\nexport const BEHAVIOR_CHOICES = " +
  JSON.stringify([...choices].sort()) +
  " as const;\nexport const BEHAVIOR_CHOICE_LABELS = " +
  JSON.stringify(choiceLabels, null, 2) +
  " as const;\n";
const dest = path.join(root, "packages/contracts/src/behavior-catalog.ts");
if (failures.length) throw Error(failures.join("\n"));
if (check) {
  if (fs.readFileSync(dest, "utf8").replaceAll("\r\n", "\n") !== output)
    throw Error(
      "Telemetry catalog changed. Run node scripts/telemetry-catalog.mjs, review labels, and commit it.",
    );
} else fs.writeFileSync(dest, output);
console.log(
  "Telemetry coverage: " +
    (Object.keys(catalog).length - 2) +
    " registered controls in " +
    files.length +
    " source files.",
);
