"""
Autonomous brand identity discovery from company websites.

Extracts brand identity, logo, colors, services, and positioning from
official websites without requiring pre-provided assets.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from pydantic import BaseModel

log = logging.getLogger(__name__)


@dataclass
class BrandDiscoveryResult:
    """Result of autonomous brand discovery."""
    company_name: str
    website_url: str
    logo_url: str | None
    favicon_url: str | None
    primary_color: str | None
    secondary_color: str | None
    accent_color: str | None
    tagline: str | None
    description: str | None
    services: list[str]
    keywords: list[str]
    social_links: dict[str, str]
    success: bool
    warnings: list[str]


class BrandDiscovery:
    """Autonomous brand identity extraction from company websites."""
    
    def __init__(self, timeout: int = 15):
        self.timeout = timeout
    
    def discover(
        self,
        company_name: str,
        website_url: str,
        business_description: str | None = None,
    ) -> BrandDiscoveryResult:
        """Extract brand identity from company website.
        
        Args:
            company_name: Company name from user input
            website_url: Official website URL
            business_description: Optional business description override
            
        Returns:
            BrandDiscoveryResult with extracted brand identity
        """
        warnings: list[str] = []
        
        # Normalize URL
        if not website_url.startswith(('http://', 'https://')):
            website_url = f'https://{website_url}'
        
        try:
            # Import here to avoid dependency issues
            import requests
            from bs4 import BeautifulSoup
        except ImportError:
            warnings.append("requests or beautifulsoup4 not available, using fallback")
            return self._fallback_discovery(company_name, website_url, business_description, warnings)
        
        try:
            # Fetch website with timeout
            response = requests.get(
                website_url,
                timeout=self.timeout,
                headers={'User-Agent': 'VidGen-BrandDiscovery/2.0'},
                allow_redirects=True,
            )
            response.raise_for_status()
            
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Extract logo URL
            logo_url = self._find_logo(soup, website_url)
            
            # Extract favicon
            favicon_url = self._find_favicon(soup, website_url)
            
            # Extract colors from CSS/meta tags
            colors = self._extract_colors(soup, response.text)
            
            # Extract tagline/slogan
            tagline = self._extract_tagline(soup)
            
            # Extract meta description
            description = self._extract_description(soup, business_description)
            
            # Extract services/products
            services = self._extract_services(soup)
            
            # Extract keywords
            keywords = self._extract_keywords(soup)
            
            # Extract social links
            social_links = self._extract_social_links(soup)
            
            if not logo_url:
                warnings.append("No logo found on website, will use favicon or generate brand card")
            
            if not colors['primary']:
                warnings.append("No brand colors detected, will use defaults")
            
            return BrandDiscoveryResult(
                company_name=company_name,
                website_url=response.url,  # Use final URL after redirects
                logo_url=logo_url,
                favicon_url=favicon_url,
                primary_color=colors['primary'],
                secondary_color=colors['secondary'],
                accent_color=colors['accent'],
                tagline=tagline,
                description=description,
                services=services,
                keywords=keywords,
                social_links=social_links,
                success=True,
                warnings=warnings,
            )
            
        except Exception as exc:
            log.warning(f"Brand discovery failed for {website_url}: {exc}")
            warnings.append(f"Website fetch failed: {type(exc).__name__}")
            return self._fallback_discovery(company_name, website_url, business_description, warnings)
    
    def _find_logo(self, soup, base_url: str) -> str | None:
        """Find logo image URL from common patterns."""
        # Try Open Graph image
        og_image = soup.find('meta', property='og:image')
        if og_image and og_image.get('content'):
            return urljoin(base_url, og_image['content'])
        
        # Try schema.org logo
        schema_logo = soup.find('meta', itemprop='logo')
        if schema_logo and schema_logo.get('content'):
            return urljoin(base_url, schema_logo['content'])
        
        # Try common logo patterns
        logo_patterns = [
            ('img', {'class': re.compile(r'logo', re.I)}),
            ('img', {'id': re.compile(r'logo', re.I)}),
            ('img', {'alt': re.compile(r'logo', re.I)}),
            ('a', {'class': re.compile(r'logo', re.I)}),
        ]
        
        for tag, attrs in logo_patterns:
            elem = soup.find(tag, attrs)
            if elem:
                if tag == 'img' and elem.get('src'):
                    return urljoin(base_url, elem['src'])
                elif tag == 'a':
                    img = elem.find('img')
                    if img and img.get('src'):
                        return urljoin(base_url, img['src'])
        
        return None
    
    def _find_favicon(self, soup, base_url: str) -> str | None:
        """Find favicon URL."""
        # Try link rel="icon"
        favicon = soup.find('link', rel=re.compile(r'icon', re.I))
        if favicon and favicon.get('href'):
            return urljoin(base_url, favicon['href'])
        
        # Default favicon.ico
        parsed = urlparse(base_url)
        return f"{parsed.scheme}://{parsed.netloc}/favicon.ico"
    
    def _extract_colors(self, soup, html: str) -> dict[str, str | None]:
        """Extract brand colors from CSS and meta tags."""
        colors = {'primary': None, 'secondary': None, 'accent': None}
        
        # Try meta theme-color
        theme_color = soup.find('meta', attrs={'name': 'theme-color'})
        if theme_color and theme_color.get('content'):
            colors['primary'] = theme_color['content']
        
        # Try to find colors in inline styles and CSS
        # Look for common patterns like --primary-color, --brand-color, etc.
        color_patterns = [
            r'--primary[_-]?color:\s*([#\w]+)',
            r'--brand[_-]?color:\s*([#\w]+)',
            r'--accent[_-]?color:\s*([#\w]+)',
            r'--secondary[_-]?color:\s*([#\w]+)',
        ]
        
        for pattern in color_patterns:
            matches = re.findall(pattern, html, re.I)
            if matches:
                if not colors['primary']:
                    colors['primary'] = matches[0]
                elif not colors['accent'] and len(matches) > 1:
                    colors['accent'] = matches[1]
                break
        
        return colors
    
    def _extract_tagline(self, soup) -> str | None:
        """Extract company tagline/slogan."""
        # Try Open Graph site_name or description
        og_desc = soup.find('meta', property='og:description')
        if og_desc and og_desc.get('content'):
            content = og_desc['content'].strip()
            # Keep only if it's tagline-length (not full description)
            if len(content) < 100:
                return content
        
        # Try first h2 or subtitle
        h2 = soup.find('h2')
        if h2:
            text = h2.get_text().strip()
            if len(text) < 100 and not text.startswith(('Contact', 'About', 'Services')):
                return text
        
        return None
    
    def _extract_description(self, soup, override: str | None) -> str | None:
        """Extract business description."""
        if override:
            return override
        
        # Try meta description
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        if meta_desc and meta_desc.get('content'):
            return meta_desc['content'].strip()
        
        # Try Open Graph description
        og_desc = soup.find('meta', property='og:description')
        if og_desc and og_desc.get('content'):
            return og_desc['content'].strip()
        
        return None
    
    def _extract_services(self, soup) -> list[str]:
        """Extract services/products list."""
        services = []
        
        # Look for services sections
        services_section = soup.find(lambda tag: tag.name in ['section', 'div'] and 
                                    re.search(r'service|product|offer', ' '.join(tag.get('class', [])), re.I))
        
        if services_section:
            # Extract list items
            items = services_section.find_all(['li', 'h3', 'h4'])
            for item in items[:5]:  # Limit to 5 services
                text = item.get_text().strip()
                if text and len(text) < 100:
                    services.append(text)
        
        return services
    
    def _extract_keywords(self, soup) -> list[str]:
        """Extract keywords from meta tags."""
        keywords = []
        
        # Try meta keywords
        meta_keywords = soup.find('meta', attrs={'name': 'keywords'})
        if meta_keywords and meta_keywords.get('content'):
            keywords = [k.strip() for k in meta_keywords['content'].split(',')[:10]]
        
        return keywords
    
    def _extract_social_links(self, soup) -> dict[str, str]:
        """Extract social media links."""
        social_links = {}
        
        social_patterns = {
            'linkedin': r'linkedin\.com/company/[\w-]+',
            'twitter': r'twitter\.com/[\w]+',
            'facebook': r'facebook\.com/[\w.]+',
            'instagram': r'instagram\.com/[\w.]+',
            'youtube': r'youtube\.com/[\w/@]+',
        }
        
        links = soup.find_all('a', href=True)
        for link in links:
            href = link['href']
            for platform, pattern in social_patterns.items():
                if re.search(pattern, href, re.I):
                    social_links[platform] = href
                    break
        
        return social_links
    
    def _fallback_discovery(
        self,
        company_name: str,
        website_url: str,
        business_description: str | None,
        warnings: list[str],
    ) -> BrandDiscoveryResult:
        """Fallback when website cannot be fetched."""
        warnings.append("Using fallback brand discovery (website unreachable)")
        
        # Generate default colors based on company name hash
        name_hash = hash(company_name.lower())
        hue = abs(name_hash) % 360
        
        return BrandDiscoveryResult(
            company_name=company_name,
            website_url=website_url,
            logo_url=None,
            favicon_url=None,
            primary_color=f'hsl({hue}, 20%, 15%)',  # Dark
            secondary_color=f'hsl({hue}, 15%, 25%)',  # Medium
            accent_color=f'hsl({(hue + 180) % 360}, 70%, 55%)',  # Complementary bright
            tagline=None,
            description=business_description,
            services=[],
            keywords=[],
            social_links={},
            success=False,
            warnings=warnings,
        )
