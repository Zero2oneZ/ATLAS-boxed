import { 
  Home, 
  Eye, 
  Share2, 
  Send, 
  History, 
  Layout, 
  MessageCircle,
  ChevronDown 
} from 'lucide-react';

export function MenuBar() {
  return (
    <div className="h-12 bg-white border-b border-gray-200 flex items-center justify-between px-4">
      <div className="flex items-center space-x-4">
        <div className="flex items-center space-x-2">
          <Home className="w-5 h-5 text-[#2262c6]" />
          <span className="font-medium text-gray-900">LaTeX Editor</span>
        </div>
        
        <div className="flex items-center space-x-2">
          <button className="flex items-center space-x-2 px-3 py-1 text-sm text-gray-600 hover:text-[#2262c6] hover:bg-gray-100 rounded transition-colors">
            <Eye className="w-4 h-4" />
            <span>Review</span>
          </button>
          
          <button className="flex items-center space-x-2 px-3 py-1 text-sm text-gray-600 hover:text-[#2262c6] hover:bg-gray-100 rounded transition-colors">
            <Share2 className="w-4 h-4" />
            <span>Share</span>
          </button>
          
          <button className="flex items-center space-x-2 px-3 py-1 text-sm text-gray-600 hover:text-[#2262c6] hover:bg-gray-100 rounded transition-colors">
            <Send className="w-4 h-4" />
            <span>Submit</span>
          </button>
          
          <button className="flex items-center space-x-2 px-3 py-1 text-sm text-gray-600 hover:text-[#2262c6] hover:bg-gray-100 rounded transition-colors">
            <History className="w-4 h-4" />
            <span>History</span>
          </button>
          
          <button className="flex items-center space-x-2 px-3 py-1 text-sm text-gray-600 hover:text-[#2262c6] hover:bg-gray-100 rounded transition-colors">
            <Layout className="w-4 h-4" />
            <span>Layout</span>
            <ChevronDown className="w-3 h-3" />
          </button>
          
          <button className="flex items-center space-x-2 px-3 py-1 text-sm text-gray-600 hover:text-[#2262c6] hover:bg-gray-100 rounded transition-colors">
            <MessageCircle className="w-4 h-4" />
            <span>Chat</span>
          </button>
        </div>
      </div>
      
      <div className="flex items-center space-x-2">
        <button className="px-4 py-2 bg-[#2262c6] hover:bg-[#1e56b0] text-white text-sm rounded transition-colors">
          Compile
        </button>
      </div>
    </div>
  );
}