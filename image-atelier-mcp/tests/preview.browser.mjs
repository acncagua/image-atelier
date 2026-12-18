// ローカルでMCPの親画面・OSの共有先を模擬し、渡したファイルの全バイトを照合する。
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {readFile} from "node:fs/promises";

const {webkit, chromium} = await import(process.env.PLAYWRIGHT_MODULE || "playwright");
const template = await readFile(new URL("../preview.html", import.meta.url), "utf8");
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const server = "https://host.invalid";
const widget = "https://preview.invalid";

async function check(engine, options, viewport, mode) {
  const browser = await engine.launch({headless:true, ...options});
  try {
    const mobile = viewport.width < 500;
    const page = await browser.newPage({viewport, isMobile:mobile, hasTouch:mobile, deviceScaleFactor:1});
    page.setDefaultTimeout(6500);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const transfers = [];
    let reads = 0;
    await page.exposeFunction("takeFile", (name, type, bytes) => {
      transfers.push({name, type, hash:digest(Buffer.from(bytes, "base64"))});
    });
    await page.addInitScript(mode => {
      if (location.hostname !== "preview.invalid") return;
      const record = async file => {
        const reader = new FileReader();
        const data = await new Promise(resolve => {
          reader.onload = () => resolve(reader.result);
          reader.readAsDataURL(file);
        });
        await window.takeFile(file.name, file.type, data.split(",")[1]);
      };
      Object.defineProperty(navigator, "canShare", {value:({files}) => mode === "share" && files[0] instanceof File});
      Object.defineProperty(navigator, "share", {value:async ({files}) => {
        if (window.cancelShare) throw new DOMException("中止", "AbortError");
        if (!navigator.userActivation.isActive) throw new Error("タップの有効期限切れ");
        await record(files[0]);
      }});
      if (mode === "fallback") {
        window.openai = {
          uploadFile:async file => { await record(file); return {fileId:"test"}; },
          getFileDownloadUrl:async () => ({downloadUrl:"https://files.invalid/verified"}),
          openExternal:({href}) => { window.opened = href; },
        };
      }
    }, mode);
    await page.route("**/*", route => {
      const url = route.request().url();
      if (url === widget + "/") return route.fulfill({contentType:"text/html; charset=utf-8", body:Buffer.from(template)});
      if (url === server + "/") return route.fulfill({contentType:"text/html; charset=utf-8", body:
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>画像プレビュー試験</title><style>body{margin:0}iframe{border:0;width:100%;height:790px}</style>'});
      return route.abort();
    });
    await page.goto(server);
    assert.equal(await page.title(), "画像プレビュー試験");
    const sample = await page.evaluate(() => {
      const canvas = document.createElement("canvas");
      canvas.width = 1920;
      canvas.height = 1088;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#197764";
      ctx.fillRect(0,0,canvas.width,canvas.height);
      return canvas.toDataURL();
    });
    // 縮小プレビューとは異なる、従来の5MB上限を超える高エントロピーの試験用PNG。
    const bytes = process.env.IA_PREVIEW_TEST_PNG
      ? await readFile(process.env.IA_PREVIEW_TEST_PNG)
      : Buffer.from(await page.evaluate(() => {
          const canvas = document.createElement("canvas");
          canvas.width = 1920;
          canvas.height = 1088;
          const ctx = canvas.getContext("2d", {alpha:false});
          const pixels = ctx.createImageData(canvas.width,canvas.height);
          for (let i = 0; i < pixels.data.length; i += 65536) {
            crypto.getRandomValues(pixels.data.subarray(i, i+65536));
          }
          for (let i = 3; i < pixels.data.length; i += 4) pixels.data[i] = 255;
          ctx.putImageData(pixels,0,0);
          return canvas.toDataURL().split(",")[1];
        }), "base64");
    if (!process.env.IA_PREVIEW_TEST_PNG) assert.ok(bytes.length > 5_000_000);
    const hash = digest(bytes);
    const jobId = "a".repeat(32);
    const assetId = "b".repeat(32);
    const partSize = Math.min(704*1024, Math.ceil(bytes.length/2));
    await page.exposeFunction("getPart", async args => {
      assert.equal(args.job_id, jobId);
      assert.ok([assetId, "c".repeat(32)].includes(args.asset_id));
      const index = args.image_part;
      assert.ok(Number.isInteger(index));
      reads++;
      return {structuredContent:{job_id:jobId, asset_id:args.asset_id, total:bytes.length, index},
        _meta:{imagePart:bytes.subarray(index*partSize,(index+1)*partSize).toString("base64"),
          sha256:mode === "corrupt" ? "0".repeat(64) : hash}};
    });
    await page.evaluate(({mode, widget, jobId, assetId, size, src}) => {
      const iframe = document.createElement("iframe");
      iframe.sandbox = "allow-scripts allow-same-origin";
      const send = obj => iframe.contentWindow.postMessage({jsonrpc:"2.0", ...obj}, "*");
      window.addEventListener("message", async ({data:m}) => {
        if (m.method === "ui/initialize") send({id:m.id,result:{hostCapabilities:mode==="host"?{downloadFile:{}}:{}}});
        if (m.method === "ui/notifications/initialized") {
          const ids = [assetId, "c".repeat(32)];
          const outputs = ids.map(id => ({id, kind:"raw", mime_type:"image/png", original_bytes:size,
            width:1920,height:1088,returned:"preview"}));
          send({method:"ui/notifications/tool-result", params:{
            structuredContent:{job_id:jobId, status:"completed", message:"完了",outputs,
              settings:{model:"gpt-image-2.6-flare",quality:"low"}},
            _meta:{previews:ids.map(id=>({id,src}))}
          }});
        }
        if (m.method === "tools/call") {
          if (m.params.name !== "ia_get_result") throw new Error("不正なツール呼び出し");
          send({id:m.id,result:await window.getPart(m.params.arguments)});
        }
        if (m.method === "ui/download-file") {
          const file = m.params.contents[0].resource;
          await window.takeFile(file.uri.split("/").at(-1), file.mimeType, file.blob);
          send({id:m.id,result:{}});
        }
      });
      iframe.src = widget;
      document.body.appendChild(iframe);
    }, {mode,widget,jobId,assetId,size:bytes.length,src:sample});
    const frame = page.frameLocator("iframe");
    const button = name => frame.getByRole("button",{name,exact:true});
    const save = button("原寸を保存");
    const share = button("共有");
    const note = frame.locator("#export-note");
    await save.waitFor({state:"visible"});
    assert.ok(await share.isVisible());
    assert.ok(await save.evaluate(el=>el.offsetHeight >= 44 && document.documentElement.scrollWidth <= innerWidth));
    await save.click();
    if (mode === "corrupt") {
      await frame.getByText(/照合に失敗/).waitFor({state:"visible"});
      assert.equal(transfers.length,0);
    } else {
      await frame.getByText(/もう一度タップ/).waitFor({state:"visible"});
      assert.equal(transfers.length,0);
      const initialReads=reads;
      await save.click();
      if (mode === "fallback") {
        await button("ChatGPT経由で開く").waitFor({state:"visible"});
        assert.equal(transfers.length,0);
        await button("ChatGPT経由で開く").click();
        await button("原寸ファイルを開く").click();
        assert.equal(await note.evaluate(()=>window.opened),"https://files.invalid/verified");
      } else {
        await frame.locator("#save:not(:disabled)").waitFor({state:"visible"});
      }
      assert.deepEqual(transfers[0],{name:"IA-"+assetId+".png",type:"image/png",hash});
      if (mode === "share") {
        await share.click();
        await frame.locator("#share:not(:disabled)").waitFor({state:"visible"});
        assert.deepEqual(transfers[1],transfers[0]);
        await share.evaluate(()=>{window.cancelShare=true;});
        await share.click();
        await frame.getByText("操作をキャンセルしました。").waitFor({state:"visible"});
        assert.equal(transfers.length,2);
        assert.equal(reads,initialReads);
        await button("次の画像").click();
        await share.click();
        await frame.getByText(/もう一度タップ/).waitFor({state:"visible"});
        assert.ok(reads>initialReads);
        await share.evaluate(()=>{window.cancelShare=false;});
        await share.click();
        await frame.locator("#share:not(:disabled)").waitFor({state:"visible"});
        assert.equal(transfers[2].name,"IA-"+"c".repeat(32)+".png");
      }
    }
    assert.deepEqual(errors,[]);
    console.log("成功",engine.name(),viewport.width,mode,bytes.length,"bytes",reads,"parts");
  } finally {
    await browser.close();
  }
}

for (const mode of ["share","fallback","corrupt"]) {
  await check(webkit, {}, {width:375,height:812}, mode);
}
await check(chromium, {channel:"msedge"}, {width:768,height:900}, "host");
