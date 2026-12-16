import ru from './ru.json';
import identity from './brand.json';

export const brand=Object.freeze({...identity,fullName:`${identity.name} ${identity.suffix}`});
export const supportedLocales=['ru'] as const;
export type MessageParams=Record<string,unknown>;
export const messages:Readonly<Record<string,string>>=Object.freeze(ru);

/** Translate text, never HTML. Angular escapes the returned value normally.
 * Params are replaced once: user content containing braces is not interpreted.
 * A missing key/argument is a programming error, caught in build/tests.
 */
export function formatMessage(pattern:string,params:MessageParams):string {
  return pattern.replace(/\{([a-zA-Z][a-zA-Z0-9_]*)\}/g,(_,name:string)=>{
    if(!Object.prototype.hasOwnProperty.call(params,name))throw new Error(`Missing message parameter: ${name}`);
    return params[name]===null||params[name]===undefined?'':String(params[name]);
  });
}
export function t(key:string,params:MessageParams={}):string {
  if(!Object.prototype.hasOwnProperty.call(messages,key))throw new Error(`Missing message: ${key}`);
  return formatMessage(messages[key],{brand:brand.fullName,brandName:brand.name,...params});
}

export function initializePresentation():void {
  document.documentElement.lang=supportedLocales[0];
  document.title=brand.fullName;
}
