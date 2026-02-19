import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react-swc';

export default defineConfig({
    plugins: [react()],
    server: {
        proxy: {
            // Proxy /api requests to the backend server
            '/connect': {
            // '/ws?phone_no=+917007998199': {
                target: 'http://0.0.0.0:7860',
                // target: 'http://localhost:7860/ws?phone_no=+1234567890',
                // target: 'http://localhost:7860/ws?email=Manish.pathak@whilter.ai&phone_no=+910123456789',
                //  // Replace with your backend URL
                changeOrigin: true,
            },
        },
    },
});
