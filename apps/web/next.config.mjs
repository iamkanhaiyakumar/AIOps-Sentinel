const api=process.env.SENTINEL_API_URL||'http://127.0.0.1:8765'
export default {
  devIndicators:false,
  async rewrites(){return [{source:'/api/:path*',destination:api+'/api/:path*'}]}
}
