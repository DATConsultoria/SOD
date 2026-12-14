import * as pdfjs from 'pdfjs-dist/build/pdf.mjs';
import {readPurchasePdf} from './pdf-converter.mjs';
import {orderSpreadsheet,orderArchive,orderFilename} from './pdf-spreadsheet.mjs';
import {readPayotCatalogFile,reconcilePayotOrders,savedPayotProducts} from './payot-catalog.mjs';
import {readPurchaseWorkbook} from './spreadsheet.mjs';
pdfjs.GlobalWorkerOptions.workerSrc='/pdf.worker.min.mjs';
window.sodPdfTransform={
  async convert(file,onProgress){
    if(file && /\.xlsx$/i.test(file.name)) return readPurchaseWorkbook(file);
    if(!file || !file.name.toLowerCase().endsWith('.pdf'))throw Error('Escolha um arquivo PDF.');
    return readPurchasePdf(pdfjs,new Uint8Array(await file.arrayBuffer()),onProgress);
  },
  orderSpreadsheet,orderArchive,orderFilename,readPayotCatalogFile,reconcilePayotOrders,savedPayotProducts
};
