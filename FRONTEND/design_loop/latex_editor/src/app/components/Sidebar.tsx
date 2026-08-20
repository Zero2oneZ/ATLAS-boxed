import { useState } from 'react';
import { 
  FileText, 
  Folder, 
  Upload, 
  Search, 
  Edit3, 
  Trash2, 
  MoreHorizontal,
  ChevronDown,
  ChevronRight,
  Plus,
  FolderPlus
} from 'lucide-react';

export function Sidebar() {
  const [outlineOpen, setOutlineOpen] = useState(true);
  
  return (
    <div className="h-full bg-gray-50 border-r border-gray-200 flex flex-col">
      {/* File Tree Panel */}
      <div className="flex-1 p-3">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-medium text-gray-900">Files</h3>
          <div className="flex space-x-1">
            <button className="w-7 h-7 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <Plus className="w-3 h-3" />
            </button>
            <button className="w-7 h-7 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <FolderPlus className="w-3 h-3" />
            </button>
            <button className="w-7 h-7 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <Upload className="w-3 h-3" />
            </button>
            <button className="w-7 h-7 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <Search className="w-3 h-3" />
            </button>
          </div>
        </div>
        
        <div className="space-y-1">
          <div className="flex items-center justify-between p-2 rounded hover:bg-gray-200 group">
            <div className="flex items-center space-x-2">
              <FileText className="w-4 h-4 text-gray-500" />
              <span className="text-sm text-gray-900">main.tex</span>
            </div>
            <div className="flex space-x-1 opacity-0 group-hover:opacity-100">
              <button className="w-5 h-5 p-0 flex items-center justify-center">
                <Edit3 className="w-3 h-3" />
              </button>
              <button className="w-5 h-5 p-0 flex items-center justify-center">
                <Trash2 className="w-3 h-3" />
              </button>
              <button className="w-5 h-5 p-0 flex items-center justify-center">
                <MoreHorizontal className="w-3 h-3" />
              </button>
            </div>
          </div>
        </div>
      </div>
      
      {/* File Outline Panel */}
      <div className="border-t border-gray-200 bg-white">
        <button 
          onClick={() => setOutlineOpen(!outlineOpen)}
          className="w-full flex items-center justify-between p-3 hover:bg-gray-50 transition-colors"
        >
          <h3 className="text-sm font-medium text-gray-900">File Outline</h3>
          {outlineOpen ? (
            <ChevronDown className="w-4 h-4 text-gray-500" />
          ) : (
            <ChevronRight className="w-4 h-4 text-gray-500" />
          )}
        </button>
        
        {outlineOpen && (
          <div className="px-3 pb-3 space-y-1">
            <div className="flex items-center space-x-2 p-2 rounded hover:bg-gray-100 cursor-pointer">
              <div className="w-2 h-2 rounded-full bg-[#2262c6]" />
              <span className="text-sm text-gray-700">Introduction</span>
            </div>
            <div className="flex items-center space-x-2 p-2 rounded hover:bg-gray-100 cursor-pointer">
              <div className="w-2 h-2 rounded-full bg-gray-300" />
              <span className="text-sm text-gray-700">Methods</span>
            </div>
            <div className="flex items-center space-x-2 p-2 rounded hover:bg-gray-100 cursor-pointer">
              <div className="w-2 h-2 rounded-full bg-gray-300" />
              <span className="text-sm text-gray-700">Results</span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}