// Dependency-free candlestick rendering/marker smoke test using a mock canvas.
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const html=fs.readFileSync(__dirname+'/../dashboard.html','utf8');
const source=html.match(/function candleChart\(candles,trades\)\{[\s\S]*?\n\}\n\$\('marketChart'\)/)[0].replace(/\n\$\('marketChart'\)$/,'');
const calls=[],ctx=new Proxy({}, {get(target,key){if(key in target)return target[key];return (...args)=>{calls.push([key,...args])}},set(target,key,v){target[key]=v;return true}});
const el={getBoundingClientRect:()=>({width:700,height:355}),getContext:()=>ctx};
let offset=0;const ohlc={value:''},sandbox={window:{devicePixelRatio:1},$:id=>id==='marketChart'?el:id==='chartOffset'?{value:String(offset)}:{value:'100'},num:(n,d=2)=>n.toFixed(d),current:{interval:'5m'},hoverIndex:null,chartGeom:null,write:(k,v)=>{if(k==='ohlc')ohlc.value=v}};
vm.createContext(sandbox);vm.runInContext(source,sandbox);
const t=1700000000000,bars=[{time:t,open:100,high:110,low:90,close:105,volume:20},{time:t+300000,open:105,high:109,low:99,close:102,volume:18,forming:true}];
sandbox.candleChart(bars,[{side:'BUY',price:103,candle_time:t},{side:'SELL',price:104,candle_time:t+300000}]);
assert(calls.some(x=>x[0]==='fillText'&&x[1]==='B'),'buy marker missing');
assert(calls.some(x=>x[0]==='fillText'&&x[1]==='S'),'sell marker missing');
assert(calls.filter(x=>x[0]==='fillRect').length>=5,'candle bodies and volume missing');
assert(ohlc.value.includes('FORMING')&&ohlc.value.includes('Paper fills: SELL'),'forming OHLC/marker detail missing');
console.log('Candlestick OHLC, volume, BUY and SELL markers verified.');

offset=1;calls.length=0;sandbox.candleChart(bars,[{side:'BUY',price:103,candle_time:t},{side:'SELL',price:104,candle_time:t+300000}]);assert(calls.some(x=>x[0]==='fillText'&&x[1]==='B'));assert(!calls.some(x=>x[0]==='fillText'&&x[1]==='S'));console.log('History slider window and marker alignment verified.');
