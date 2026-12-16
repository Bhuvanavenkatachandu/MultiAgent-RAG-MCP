import React, { useState, useRef } from 'react';
import { Upload, Loader2 } from 'lucide-react';
import { uploadDocument } from '../services/api';

interface FileUploadProps {
  onUploadSuccess: (filename: string) => void;
}

const VALID_EXTENSIONS = ['.pdf', '.docx', '.txt', '.md'];

export const FileUpload: React.FC<FileUploadProps> = ({ onUploadSuccess }) => {
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [status, setStatus] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFileProcess = async (file: File) => {
    const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();

    if (!VALID_EXTENSIONS.includes(ext)) {
      setStatus({ type: 'error', text: 'Use a PDF, DOCX, TXT or MD file.' });
      return;
    }

    setIsUploading(true);
    setStatus(null);

    try {
      const res = await uploadDocument(file);
      setStatus({ type: 'success', text: res.message || `${file.name} is indexed.` });
      onUploadSuccess(file.name);
    } catch (err: any) {
      setStatus({
        type: 'error',
        text: err.message || 'Upload failed. Check the file and try again.',
      });
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file && !isUploading) void handleFileProcess(file);
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) void handleFileProcess(file);
  };

  return (
    <div>
      <input
        ref={fileInputRef}
        id="document-upload"
        type="file"
        accept={VALID_EXTENSIONS.join(',')}
        className="peer sr-only"
        onChange={handleFileChange}
        disabled={isUploading}
      />
      <label
        htmlFor="document-upload"
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={handleDrop}
        className={`flex cursor-pointer items-start gap-2.5 rounded-md border border-dashed px-3 py-2.5 text-meta peer-focus-visible:ring-2 peer-focus-visible:ring-accent ${
          isDragging
            ? 'border-accent bg-accent-soft text-accent'
            : 'border-fg-subtle/60 text-fg-muted hover:border-accent hover:text-accent'
        } ${isUploading ? 'pointer-events-none opacity-70' : ''}`}
      >
        {isUploading ? (
          <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
        ) : (
          <Upload className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        )}
        <span>
          <span className="block font-medium">{isUploading ? 'Indexing document…' : 'Add a document'}</span>
          <span className="block text-fg-subtle">Drop a PDF, DOCX, TXT or MD file</span>
        </span>
      </label>

      {status && (
        <p
          role="status"
          className={`mt-2 border-l-2 py-0.5 pl-2.5 text-meta ${
            status.type === 'success' ? 'border-ok text-ok' : 'border-danger text-danger'
          }`}
        >
          {status.text}
        </p>
      )}
    </div>
  );
};

export default FileUpload;
