export default {
  devIndicators:false,
  async rewrites(){return [{source:'/api/:path*',destination:'http://127.0.0.1:8765/api/:path*'}]}
}
