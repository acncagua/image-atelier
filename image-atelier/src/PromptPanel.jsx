import React from 'react';
import InstructionEditor from './InstructionEditor';
import TagTextarea from './TagTextarea';

export default function PromptPanel({mode,onMode,local,p,editors,onInstructions,onNegative,referenceEnabled,onReferenceChange,onInitialPrompt,actions,children}){
 return <section className="prompt-panel" aria-label="プロンプト・指示の編集">
  <div className="prompt-panel-heading"><h2>プロンプト・指示</h2><div className="prompt-panel-tools">
   {onInitialPrompt?<button type="button" title="作成する内容とネガティブプロンプトを初期値に置き換えます" onClick={onInitialPrompt}>初期プロンプト</button>:null}
   <div className="prompt-mode-switch" role="group" aria-label="入力方式">
    <button type="button" aria-pressed={mode==='tags'} onClick={()=>onMode('tags')}>タグ入力</button>
    <button type="button" aria-pressed={mode==='instructions'} onClick={()=>onMode('instructions')}>指示・プリセット</button>
   </div>
  </div></div>
  <div className={'prompt-fields prompt-fields-'+mode}>
   <InstructionEditor presentation={mode} tagCompletion={local} referenceEnabled={referenceEnabled} onReferenceChange={onReferenceChange} title={local?'作成する内容':undefined} kind="change" value={editors.change} onChange={editor=>onInstructions('change',editor)}/>
   {local?<label className="field prompt-negative">ネガティブプロンプト<TagTextarea aria-label="ネガティブプロンプト" value={p.qwen_negative||''} onChange={onNegative}/>{(p.qwen_cfg??1)===1&&p.qwen_negative?<small>CFGが1のため、このネガティブプロンプトは適用されません。</small>:null}</label>:<InstructionEditor presentation={mode} kind="keep" value={editors.keep} onChange={editor=>onInstructions('keep',editor)}/>}
  </div>
  <div className="prompt-panel-footer">{actions}{children}</div>
 </section>;
}
