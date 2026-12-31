import capabilities from '../capabilities.json' with {type:'json'};
import {localModels} from './localModels.js';

const models=new Set(['qwen-image-3.5',...Object.keys(capabilities.models),...Object.keys(localModels)]);
const valid=value=>value==='tags'||value==='instructions';
export function restorePromptModes(saved){
 if(!saved||typeof saved!=='object'||Array.isArray(saved))return {};
 return Object.fromEntries(Object.entries(saved).filter(([model,mode])=>models.has(model)&&valid(mode)));
}
export function promptEditorMode(model,preferences={}){
 return Object.hasOwn(preferences,model)&&valid(preferences[model])?preferences[model]:model==='SDXL'?'tags':'instructions';
}
