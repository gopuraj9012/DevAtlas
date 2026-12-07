using System.Collections.Generic;
using System.Linq;
using Shop.WebForms.Models;

namespace Shop.WebForms.Services
{
    public class ProductService
    {
        private static readonly List<Product> All = new List<Product>
        {
            new Product { Id = 1, Name = "Tea", Price = 3.5m, Stock = 10 },
            new Product { Id = 2, Name = "Coffee", Price = 4.25m, Stock = 0 },
        };

        public IEnumerable<Category> Categories()
        {
            return new[] { new Category { Id = 1, Name = "Drinks" } };
        }

        public IEnumerable<Product> ByCategory(string categoryId)
        {
            return All.OrderBy(p => p.Name);
        }

        public IEnumerable<Offer> Offers()
        {
            return new[] { new Offer { Title = "Spring", Discount = 0.1m } };
        }
    }
}
