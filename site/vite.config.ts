import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({plugins:[react()],server:{host:'127.0.0.1',port:5173,proxy:{'/photo-api':{target:'http://127.0.0.1:8099',rewrite:path=>path.replace(/^\/photo-api/,'')}}},build:{outDir:'dist',emptyOutDir:true}});
